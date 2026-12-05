extern alias usb;

using System.Buffers.Binary;
using System.IO.Pipes;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text.Json;
using HIDMaestro;
using Usb = usb::HIDMaestro;

namespace VaporLockControllerHost;

/// <summary>
/// Local companion and approved Windows service for the optional Xbox bridge.
/// It owns the virtual HID device and accepts compact controller snapshots
/// from the native engine over a per-session named pipe. No network service,
/// device identity, or controller data leaves this computer.
/// </summary>
internal static class Program
{
    private static ControllerSessionStatus? sessionStatus;
    private const int ManualStickThreshold = 6000;

    private const byte PhysicalConnected = 1 << 0;
    private const byte ProxyMode = 1 << 1;
    private const byte LeftStickOutput = 1 << 2;
    private const byte TrackingActive = 1 << 3;
    private const byte ManualPriority = 1 << 4;

    private static readonly HashSet<string> CompatibleProfiles = new(StringComparer.OrdinalIgnoreCase)
    {
        "vapor-lock-xbox-one-windows",
        "xbox-one-original",
        "xbox-one-rev1",
        "xbox-one-s",
        "xbox-one-s-bt",
        "xbox-series-xs",
        "xbox-series-xs-bt",
    };

    private static async Task<int> Main(string[] args)
    {
        if (args is ["--session-service"])
        {
            try { return ControllerWindowsServiceRunner.Run(token => ControllerSessionService.ServeAsync(ServeSessionAsync, token)); }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                return 1;
            }
        }
        Options options;
        try
        {
            options = Options.Parse(args);
        }
        catch (ArgumentException error)
        {
            Console.Error.WriteLine(error.Message);
            return 2;
        }

        if (options.SelfTest)
            return await SelfTestAsync(options.Profile);

        if (string.IsNullOrWhiteSpace(options.StatusFile))
        {
            Console.Error.WriteLine("--status-file is required for a controller-host session.");
            return 2;
        }

        try
        {
            sessionStatus = new ControllerSessionStatus(options.StatusFile);
            return options.ServiceSession ? await RunSessionClientAsync(options) : await RunAsync(options);
        }
        catch (Exception error)
        {
            try { WriteStatus(options, "failed", FriendlyError(error), null); } catch (IOException) { }
            Console.Error.WriteLine(error);
            return 1;
        }
        finally { sessionStatus?.Dispose(); sessionStatus = null; }
    }

    private static async Task<int> SelfTestAsync(string profileId)
    {
        try
        {
            VerifySessionPipeSecurity();
            VerifyVerticalAxisConvention();
            await VerifyFrameReaderAsync();
            foreach (var resource in ControllerResources.Files)
            {
                using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(resource.Name)
                    ?? throw new InvalidDataException($"Missing controller resource {resource.FileName}.");
                if (stream.Length != resource.Bytes || Convert.ToHexStringLower(SHA256.HashData(stream)) != resource.SHA256)
                    throw new InvalidDataException($"Controller resource integrity check failed for {resource.FileName}.");
            }
            foreach (var id in CompatibleProfiles)
                VerifyNeutralFrame(VaporLockIntegration.EmbeddedProfile(id));
            var signedPackages = ControllerSignedPayload.Embedded;
            if (signedPackages) ControllerSignedPayload.VerifyEmbedded();
            ControllerUsbTransport.VerifyEmbedded();
            using var usbContext = new Usb.HMContext(Usb.HMBackend.Usbip);
            usbContext.LoadDefaultProfiles();
            foreach (var id in CompatibleProfiles)
                VerifyUsbNeutralFrame(ControllerUsbTransport.Resolve(usbContext, id));
            var deviceName = signedPackages ? VaporLockIntegration.EmbeddedProfile(profileId).Name
                : ControllerUsbTransport.Resolve(usbContext, profileId).Name;
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                state = "self-test",
                message = "Verified controller profiles, driver resources and frame handling without a driver context.",
                profile = profileId,
                device_name = deviceName,
                compatible = true,
                pipe_access = "current-user",
                protocol_version = ControllerFrameReader.Version,
                profiles_verified = CompatibleProfiles.Count,
                driver_resources_verified = ControllerResources.Files.Length,
                windows_signed_packages_verified = signedPackages,
                signed_usb_transport_verified = true,
                signed_usb_ready_protocol = 1,
                neutralization = "verified",
            }));
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(FriendlyError(error));
            return 1;
        }
    }

    private static async Task VerifyFrameReaderAsync()
    {
        var bytes = new byte[ControllerFrameReader.FrameSize];
        BinaryPrimitives.WriteUInt32LittleEndian(bytes, ControllerFrameReader.Magic);
        BinaryPrimitives.WriteUInt16LittleEndian(bytes.AsSpan(4), ControllerFrameReader.Version);
        BinaryPrimitives.WriteUInt16LittleEndian(bytes.AsSpan(6), 0x1000);
        using var input = new FrameTestStream(bytes, bytes.Length);
        BinaryPrimitives.WriteUInt64LittleEndian(bytes.AsSpan(24), ControllerFrameReader.CurrentTick());
        var submitted = new List<ControllerFrame>();
        var neutralized = 0;
        await ControllerFrameReader.ConsumeAsync(input, submitted.Add, () => neutralized++, CancellationToken.None);
        if (submitted.Count != 1 || submitted[0].Buttons != 0x1000 || neutralized != 1 || input.Reads != 2)
            throw new InvalidDataException("Controller stream failed to read the available frame at once and release input at EOF.");

        BinaryPrimitives.WriteUInt64LittleEndian(bytes.AsSpan(24), ControllerFrameReader.CurrentTick());
        using var fragmented = new FrameTestStream(bytes, 3);
        await ControllerFrameReader.ConsumeAsync(fragmented, submitted.Add, () => neutralized++, CancellationToken.None);
        if (submitted.Count != 2 || submitted[0] != submitted[1] || neutralized != 2)
            throw new InvalidDataException("Controller stream changed a fragmented frame.");

        using var truncated = new FrameTestStream(bytes[..7], 3);
        try
        {
            await ControllerFrameReader.ConsumeAsync(truncated, submitted.Add, () => neutralized++, CancellationToken.None);
            throw new InvalidDataException("Controller stream accepted a partial frame.");
        }
        catch (EndOfStreamException) when (submitted.Count == 2 && neutralized == 3)
        {
        }

        bytes[4] = 0;
        input.Position = 0;
        try
        {
            await ControllerFrameReader.ConsumeAsync(input, submitted.Add, () => neutralized++, CancellationToken.None);
        }
        catch (InvalidDataException) when (submitted.Count == 2 && neutralized == 4)
        {
            return;
        }
        throw new InvalidDataException("Controller stream accepted an incompatible frame.");
    }

    private sealed class FrameTestStream(byte[] data, int maxRead) : MemoryStream(data)
    {
        public int Reads { get; private set; }

        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken token = default)
        {
            ++Reads;
            return base.ReadAsync(buffer[..Math.Min(maxRead, buffer.Length)], token);
        }
    }

    private static async Task<int> RunAsync(Options options)
    {
        if (!IsElevated())
            throw new UnauthorizedAccessException("Windows administrator approval is required to manage the Xbox One-compatible virtual controller.");

        using var platform = new WindowsControllerComponentPlatform();
        var transaction = new ControllerComponentTransaction(platform);
        if (options.RepairLegacy)
        {
            if (platform.Read() is { Phase: not "removed" })
                throw new IOException("VaporLock already has a controller installation record. Use Install or repair controller support for that installation.");
            WriteStatus(options, "repairing", "Checking for an old controller setup marker.", null);
            var repaired = ControllerRuntimeOwnership.RepairLegacyConfiguration();
            WriteStatus(options, "repaired", repaired
                ? "The old setup marker was backed up. You can now install controller support."
                : "There is no leftover setup marker to repair.", null);
            return 0;
        }
        if (options.Uninstall)
        {
            WriteStatus(options, "removing", "Removing Vapor Lock's local Xbox-compatible controller component.", null);
            var usbApproved = ControllerUsbTransport.Approved(platform.Storage);
            var legacy = platform.Read();
            if (usbApproved || legacy is not null) ControllerSessionServiceRegistration.Remove(platform.Storage);
            if (usbApproved) ControllerUsbTransport.Approve(platform.Storage, false);
            if (legacy is not null || !usbApproved) transaction.Remove();
            WriteStatus(options, "uninstalled", usbApproved
                ? "VaporLock controller support was removed. The shared signed USB transport remains installed."
                : "VaporLock-managed controller support was removed. Foreign and preexisting components were preserved.", null);
            return 0;
        }
        if (options.InstallOnly)
        {
            WriteStatus(options, "installing", "Installing or repairing explicitly approved VaporLock-managed controller support.", null);
            var useUsb = !ControllerSignedPayload.Embedded && !options.MachineTrustConsent;
            if (useUsb) ControllerUsbTransport.Install();
            else transaction.Install(options.MachineTrustConsent);
            ControllerSessionServiceRegistration.Install(platform.Storage);
            ControllerUsbTransport.Approve(platform.Storage, useUsb);
            WriteStatus(options, "installed", "Controller support is installed for this account. Start a session to verify the virtual device.", null, options.Profile);
            return 0;
        }

        // The original direct host entry point remains available for callers with
        // an already elevated process. The desktop app uses the approved service.
        using var stop = new CancellationTokenSource();
        var stopWatcher = WatchStopFileAsync(options.StopFile, stop);
        try
        {
            await RunControllerAsync(platform, options.Profile, options.PipeName!, null,
                (state, message, slot, _) => WriteStatus(options, state, message, slot, options.Profile), stop.Token);
        }
        finally
        {
            stop.Cancel();
            try { await stopWatcher; } catch (OperationCanceledException) { }
        }
        WriteStatus(options, "stopped", "The virtual controller was removed.", null, options.Profile);
        return 0;
    }

    private static async Task ServeSessionAsync(ControllerServiceRequest request, SecurityIdentifier user,
        Action<string, string, bool> report, CancellationToken stopping)
    {
        if (!ValidPipeName(request.Pipe) || request.Profile is null || !CompatibleProfiles.Contains(request.Profile))
            throw new ArgumentException("The controller session request is invalid.");
        stopping.ThrowIfCancellationRequested();
        using var platform = new WindowsControllerComponentPlatform();
        await RunControllerAsync(platform, request.Profile, request.Pipe, user,
            (state, message, _, signedUsb) => report(state, message, signedUsb), stopping);
    }

    private static async Task<int> RunSessionClientAsync(Options options)
    {
        WriteStatus(options, "starting", "Starting the approved Windows controller service.", null, options.Profile);
        var slotsBefore = ControllerXInputSlots.Capture();
        var failed = false;
        var request = new ControllerServiceRequest(options.PipeName!, options.Profile);
        await ControllerSessionService.RunClientAsync(request, options.StopFile!, async (update, sessionCurrent) =>
        {
            var slot = update.State == "ready" ? await ControllerXInputSlots.WaitForAttachmentAsync(slotsBefore, TimeSpan.FromSeconds(8),
                () => WriteStatus(options, "creating", "Move a stick on the physical controller to identify it.", null, options.Profile)) : null;
            var message = slot is int index ? $"Xbox-compatible controller ready in Controller {index + 1}." : update.Message;
            if (update.State == "failed") failed = true;
            var current = update.State == "ready" && sessionCurrent();
            if (update.State == "ready" && !current) return;
            WriteStatus(options, update.State, message, slot, options.Profile, update.ConfirmsSignedUsb(request, current));
        });
        return failed ? 1 : 0;
    }

    private delegate void SessionReport(string state, string message, int? virtualSlot, bool signedUsb = false);

    private static async Task RunControllerAsync(WindowsControllerComponentPlatform platform, string profileId,
        string pipeName, SecurityIdentifier? serviceUser, SessionReport report, CancellationToken stopping)
    {
        report("starting", "Opening the installed controller support.", null);
        if (ControllerUsbTransport.Approved(platform.Storage))
        {
            await RunUsbControllerAsync(profileId, pipeName, serviceUser, report, stopping);
            return;
        }
        var record = platform.Read() ?? throw new IOException("Install or repair controller support in Movement before starting it.");
        using var ownership = new ControllerRuntimeOwnership(platform, record);
        VaporLockIntegration.Configure(ownership);
        using var context = new HMContext();
        LoadProfiles(context);
        var profile = ResolveProfile(context, profileId);
        var slotsBefore = serviceUser is null ? ControllerXInputSlots.Capture() : null;
        stopping.ThrowIfCancellationRequested();
        using var pipe = OpenInputPipe(pipeName, serviceUser);
        report("creating", $"Creating {profile.Name}.", null);
        var controller = context.CreateController(profile);
        try
        {
            var virtualSlot = slotsBefore is null ? null : await ControllerXInputSlots.WaitForAttachmentAsync(slotsBefore, TimeSpan.FromSeconds(2));
            var message = virtualSlot is int slot ? $"Xbox-compatible controller ready in Controller {slot + 1}."
                : "Xbox-compatible controller ready through Windows HID/GameInput.";
            report("ready", message, virtualSlot);
            using var stop = CancellationTokenSource.CreateLinkedTokenSource(ownership.ConflictToken, stopping);
            try
            {
                await WaitForEngineAsync(pipe, stop.Token);
                await ConsumeFramesAsync(pipe, controller, profile, stop.Token, ownership.AssertInputsHeld);
            }
            catch (OperationCanceledException) when (stop.IsCancellationRequested)
            { ownership.AssertInputsHeld(); }
        }
        finally
        {
            try { controller.Dispose(); }
            finally { ownership.AssertRemoved(); }
        }
    }

    private static async Task RunUsbControllerAsync(string profileId, string pipeName, SecurityIdentifier? serviceUser,
        SessionReport report, CancellationToken stopping)
    {
        using var context = new Usb.HMContext(Usb.HMBackend.Usbip);
        ControllerUsbTransport.AssertInstalled(context);
        context.LoadDefaultProfiles();
        var profile = ControllerUsbTransport.Resolve(context, profileId);
        var slotsBefore = serviceUser is null ? ControllerXInputSlots.Capture() : null;
        stopping.ThrowIfCancellationRequested();
        using var pipe = OpenInputPipe(pipeName, serviceUser);
        report("creating", $"Creating {profile.Name} through the signed Xbox One transport.", null);
        using var controller = context.CreateController(profile, "VaporLock-" + profileId, Usb.HMBackend.Usbip);
        var axes = Usb.HMGamepadStateHelpers.StandardAxes(profile);
        var state = new Usb.HMGamepadState { Axes = axes };
        void Submit(ControllerFrame frame)
        {
            ApplyUsbFrame(ref state, axes, frame);
            controller.SubmitState(in state);
        }
        Submit(default);
        var slot = slotsBefore is null ? null : await ControllerXInputSlots.WaitForAttachmentAsync(slotsBefore, TimeSpan.FromSeconds(2));
        stopping.ThrowIfCancellationRequested();
        report("ready", "Xbox-compatible controller ready through the signed Xbox One transport.", slot,
            signedUsb: serviceUser is not null);
        try
        {
            await WaitForEngineAsync(pipe, stopping);
            await ControllerFrameReader.ConsumeAsync(pipe, Submit, () => Submit(default), stopping);
        }
        catch (OperationCanceledException) when (stopping.IsCancellationRequested) { }
    }

    private static NamedPipeServerStream OpenInputPipe(string pipeName, SecurityIdentifier? user) => user is null
        ? NamedPipeServerStreamAcl.Create(pipeName, PipeDirection.In, 1, PipeTransmissionMode.Byte,
            PipeOptions.Asynchronous, 0, 0, CreateSessionPipeSecurity(), HandleInheritability.None, (PipeAccessRights)0)
        : ControllerSessionService.CreateLocalPipe(pipeName, user, engineFrames: true);

    private static async Task WaitForEngineAsync(NamedPipeServerStream pipe, CancellationToken stopping)
    {
        using var connection = CancellationTokenSource.CreateLinkedTokenSource(stopping);
        connection.CancelAfter(TimeSpan.FromSeconds(15));
        try { await pipe.WaitForConnectionAsync(connection.Token); }
        catch (OperationCanceledException) when (!stopping.IsCancellationRequested)
        { throw new IOException("The controller session was ready but the engine did not connect."); }
    }

    private static bool ValidPipeName(string? value)
        => value is { Length: 52 } && System.Text.RegularExpressions.Regex.IsMatch(value, @"\AVaporLockController-[0-9a-f]{32}\z");

    private static HMProfile ResolveProfile(HMContext context, string profileId)
    {
        if (!CompatibleProfiles.Contains(profileId))
            throw new ArgumentException("Choose one of Vapor Lock's supported Xbox One or Xbox Series controller identities.");
        var result = context.GetProfile(profileId)
            ?? throw new InvalidOperationException($"The required controller profile '{profileId}' is unavailable.");
        if (result.DriverMode != "xinputhid" || result.RequiresUsbipBackend)
            throw new InvalidOperationException("This bridge requires the embedded Xbox One/Series Windows profile.");
        return result;
    }

    private static int LoadProfiles(HMContext context)
    {
        return context.LoadDefaultProfiles();
    }

    private static async Task ConsumeFramesAsync(Stream stream, HMController controller, HMProfile profile, CancellationToken token, Action assertInputs)
    {
        var axes = HMGamepadStateHelpers.StandardAxes(profile);
        var state = new HMGamepadState { Axes = axes };
        void Submit(ControllerFrame frame)
        {
            assertInputs();
            ApplyFrame(ref state, axes, frame);
            controller.SubmitState(in state);
        }
        await ControllerFrameReader.ConsumeAsync(stream, Submit, () => Submit(default), token);
    }

    private static void ApplyFrame(ref HMGamepadState state, Dictionary<HMAxis, float> axes, ControllerFrame frame)
    {
        var output = TranslateFrame(frame);
        axes[HMAxis.X] = output.LeftX;
        axes[HMAxis.Y] = output.LeftY;
        axes[HMAxis.Rx] = output.RightX;
        axes[HMAxis.Ry] = output.RightY;
        axes[HMAxis.Z] = output.LeftTrigger;
        axes[HMAxis.Rz] = output.RightTrigger;
        state.Buttons = output.Buttons;
        state.Hat = output.Hat;
    }

    private static void ApplyUsbFrame(ref Usb.HMGamepadState state, Dictionary<Usb.HMAxis, float> axes, ControllerFrame frame)
    {
        var output = TranslateFrame(frame);
        axes[Usb.HMAxis.X] = output.LeftX;
        axes[Usb.HMAxis.Y] = output.LeftY;
        axes[Usb.HMAxis.Rx] = output.RightX;
        axes[Usb.HMAxis.Ry] = output.RightY;
        axes[Usb.HMAxis.Z] = output.LeftTrigger;
        axes[Usb.HMAxis.Rz] = output.RightTrigger;
        state.Buttons = (Usb.HMButton)(uint)output.Buttons;
        state.Hat = (Usb.HMHat)(byte)output.Hat;
    }

    private readonly record struct OutputReport(float LeftX, float LeftY, float RightX, float RightY,
        float LeftTrigger, float RightTrigger, HMButton Buttons, HMHat Hat);

    private static OutputReport TranslateFrame(ControllerFrame frame)
    {
        var proxy = (frame.Flags & ProxyMode) != 0 && (frame.Flags & PhysicalConnected) != 0;
        var leftX = proxy ? NormalizeStick(frame.LeftX) : 0.5f;
        var leftY = proxy ? NormalizeVerticalStick(frame.LeftY) : 0.5f;
        var rightX = proxy ? NormalizeStick(frame.RightX) : 0.5f;
        var rightY = proxy ? NormalizeVerticalStick(frame.RightY) : 0.5f;
        var leftTrigger = proxy ? frame.LeftTrigger / 255.0f : 0.0f;
        var rightTrigger = proxy ? frame.RightTrigger / 255.0f : 0.0f;

        var trackingActive = (frame.Flags & TrackingActive) != 0;
        if (trackingActive)
        {
            var outputOnLeft = (frame.Flags & LeftStickOutput) != 0;
            var manualPriority = (frame.Flags & ManualPriority) != 0;
            var physicalX = outputOnLeft ? frame.LeftX : frame.RightX;
            var physicalY = outputOnLeft ? frame.LeftY : frame.RightY;
            var physicalStickActive = Math.Abs((int)physicalX) >= ManualStickThreshold
                                      || Math.Abs((int)physicalY) >= ManualStickThreshold;
            if (!manualPriority || !physicalStickActive)
            {
                if (outputOnLeft)
                {
                    leftX = NormalizeStick(frame.TrackingX);
                    leftY = NormalizeVerticalStick(frame.TrackingY);
                }
                else
                {
                    rightX = NormalizeStick(frame.TrackingX);
                    rightY = NormalizeVerticalStick(frame.TrackingY);
                }
            }
        }

        return new(leftX, leftY, rightX, rightY, leftTrigger, rightTrigger,
            proxy ? MapButtons(frame.Buttons) : HMButton.None, proxy ? MapHat(frame.Buttons) : HMHat.None);
    }

    private static HMButton MapButtons(ushort buttons)
    {
        HMButton mapped = HMButton.None;
        if ((buttons & 0x1000) != 0) mapped |= HMButton.A;
        if ((buttons & 0x2000) != 0) mapped |= HMButton.B;
        if ((buttons & 0x4000) != 0) mapped |= HMButton.X;
        if ((buttons & 0x8000) != 0) mapped |= HMButton.Y;
        if ((buttons & 0x0100) != 0) mapped |= HMButton.LeftBumper;
        if ((buttons & 0x0200) != 0) mapped |= HMButton.RightBumper;
        if ((buttons & 0x0020) != 0) mapped |= HMButton.Back;
        if ((buttons & 0x0010) != 0) mapped |= HMButton.Start;
        if ((buttons & 0x0040) != 0) mapped |= HMButton.LeftStick;
        if ((buttons & 0x0080) != 0) mapped |= HMButton.RightStick;
        return mapped;
    }

    private static HMHat MapHat(ushort buttons)
    {
        var up = (buttons & 0x0001) != 0;
        var down = (buttons & 0x0002) != 0;
        var left = (buttons & 0x0004) != 0;
        var right = (buttons & 0x0008) != 0;
        if (up && right) return HMHat.NorthEast;
        if (down && right) return HMHat.SouthEast;
        if (down && left) return HMHat.SouthWest;
        if (up && left) return HMHat.NorthWest;
        if (up) return HMHat.North;
        if (right) return HMHat.East;
        if (down) return HMHat.South;
        if (left) return HMHat.West;
        return HMHat.None;
    }

    private static float NormalizeStick(short value) => Math.Clamp(0.5f + value / 65534.0f, 0.0f, 1.0f);

    // XInput reports positive Y as up, while the Xbox HID profile represents
    // an upward stick position at the low end of its normalized axis. Convert
    // at this boundary so physical passthrough, the Windows tester, and the
    // generated tracking vector agree on the same direction.
    private static float NormalizeVerticalStick(short value) => 1.0f - NormalizeStick(value);

    private static void VerifyVerticalAxisConvention()
    {
        var up = NormalizeVerticalStick(short.MaxValue);
        var neutral = NormalizeVerticalStick(0);
        var down = NormalizeVerticalStick(short.MinValue);
        if (!(up < neutral && neutral < down && up <= 0.001f && down >= 0.999f))
            throw new InvalidOperationException("The Xbox HID vertical-axis convention is invalid.");
    }

    private static void VerifyNeutralFrame(HMProfile profile)
    {
        var axes = HMGamepadStateHelpers.StandardAxes(profile);
        var state = new HMGamepadState { Axes = axes };
        ApplyFrame(ref state, axes, new ControllerFrame(0xffff, 255, 255,
            short.MinValue, short.MaxValue, short.MaxValue, short.MinValue, 200, -300,
            PhysicalConnected | ProxyMode | TrackingActive | ManualPriority));
        ApplyFrame(ref state, axes, default);
        if (state.Buttons != HMButton.None || state.Hat != HMHat.None
            || axes[HMAxis.X] != 0.5f || axes[HMAxis.Y] != 0.5f
            || axes[HMAxis.Rx] != 0.5f || axes[HMAxis.Ry] != 0.5f
            || axes[HMAxis.Z] != 0.0f || axes[HMAxis.Rz] != 0.0f)
            throw new InvalidOperationException("Controller neutralization did not release every mapped input.");
    }

    private static void VerifyUsbNeutralFrame(Usb.HMProfile profile)
    {
        var axes = Usb.HMGamepadStateHelpers.StandardAxes(profile);
        var state = new Usb.HMGamepadState { Axes = axes };
        ApplyUsbFrame(ref state, axes, new ControllerFrame(0x1101, 255, 255,
            short.MinValue, short.MaxValue, short.MaxValue, short.MinValue, 0, 0,
            PhysicalConnected | ProxyMode));
        if (state.Buttons != (Usb.HMButton.A | Usb.HMButton.LeftBumper) || state.Hat != Usb.HMHat.North)
            throw new InvalidOperationException("The signed transport did not map Xbox buttons and the D-pad.");
        ApplyUsbFrame(ref state, axes, default);
        if (state.Buttons != Usb.HMButton.None || state.Hat != Usb.HMHat.None
            || axes[Usb.HMAxis.X] != 0.5f || axes[Usb.HMAxis.Y] != 0.5f
            || axes[Usb.HMAxis.Rx] != 0.5f || axes[Usb.HMAxis.Ry] != 0.5f
            || axes[Usb.HMAxis.Z] != 0.0f || axes[Usb.HMAxis.Rz] != 0.0f)
            throw new InvalidOperationException("The signed transport did not neutralize the Xbox controller state.");
    }

    private static async Task WatchStopFileAsync(string? stopFile, CancellationTokenSource stop)
    {
        if (string.IsNullOrWhiteSpace(stopFile))
            return;
        while (!stop.IsCancellationRequested)
        {
            if (File.Exists(stopFile))
            {
                stop.Cancel();
                return;
            }
            await Task.Delay(100, stop.Token);
        }
    }

    private static bool IsElevated()
    {
        using var identity = WindowsIdentity.GetCurrent();
        return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
    }

    private static PipeSecurity CreateSessionPipeSecurity()
    {
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User
            ?? throw new UnauthorizedAccessException("Windows could not identify the local user for the controller bridge.");
        var security = new PipeSecurity();
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        security.SetOwner(user);
        security.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.FullControl, AccessControlType.Allow));
        return security;
    }

    private static void VerifySessionPipeSecurity()
    {
        using var pipe = NamedPipeServerStreamAcl.Create(
            "VaporLockControllerAclCheck-" + Guid.NewGuid().ToString("N"),
            PipeDirection.In,
            1,
            PipeTransmissionMode.Byte,
            PipeOptions.Asynchronous,
            0,
            0,
            CreateSessionPipeSecurity(),
            HandleInheritability.None,
            (PipeAccessRights)0);
    }

    internal static string SerializeStatus(string state, string message, int? virtualSlot, string? profile,
        bool serviceSession, bool signedUsb) =>
        JsonSerializer.Serialize(new
        {
            state,
            message,
            profile,
            virtual_slot = virtualSlot,
            signed_usb_transport = serviceSession && state == "ready" && signedUsb,
            bridge = "xbox-one-hid",
            protocol_version = ControllerFrameReader.Version,
        });
    private static void WriteStatus(Options options, string state, string message, int? virtualSlot, string? profile = null,
        bool signedUsb = false)
    {
        var payload = SerializeStatus(state, message, virtualSlot, profile, options.ServiceSession, signedUsb);
        Console.WriteLine(payload);
        Console.Out.Flush();
        if (string.IsNullOrWhiteSpace(options.StatusFile))
            return;
        sessionStatus?.Write(payload);
    }

    private static string FriendlyError(Exception error) => error switch
    {
        UnauthorizedAccessException => "Windows administrator approval is required for the Xbox One-compatible controller bridge.",
        ArgumentException => error.Message,
        _ => error.Message,
    };

    private sealed class Options
    {
        public string? PipeName { get; private init; }
        public string Profile { get; private init; } = "vapor-lock-xbox-one-windows";
        public string? StatusFile { get; private init; }
        public string? StopFile { get; private init; }
        public bool InstallOnly { get; private init; }
        public bool MachineTrustConsent { get; private init; }
        public bool Uninstall { get; private init; }
        public bool RepairLegacy { get; private init; }
        public bool SelfTest { get; private init; }
        public bool ServiceSession { get; private init; }

        public static Options Parse(string[] args)
        {
            string? pipe = null;
            string? status = null;
            string? stop = null;
            var profile = "vapor-lock-xbox-one-windows";
            var installOnly = false;
            var trustConsent = false;
            var uninstall = false;
            var repairLegacy = false;
            var selfTest = false;
            var serviceSession = false;
            for (var index = 0; index < args.Length; index++)
            {
                var argument = args[index];
                string Next()
                {
                    if (++index >= args.Length || string.IsNullOrWhiteSpace(args[index]))
                        throw new ArgumentException($"{argument} requires a value.");
                    return args[index];
                }
                switch (argument)
                {
                    case "--pipe": pipe = Next(); break;
                    case "--profile": profile = Next(); break;
                    case "--status-file": status = Next(); break;
                    case "--stop-file": stop = Next(); break;
                    case "--install-only": installOnly = true; break;
                    case "--machine-trust-consent": trustConsent = true; break;
                    case "--uninstall": uninstall = true; break;
                    case "--repair-leftover": repairLegacy = true; break;
                    case "--self-test": selfTest = true; break;
                    case "--service-session": serviceSession = true; break;
                    default: throw new ArgumentException($"Unknown option: {argument}");
                }
            }
            var maintenance = installOnly || uninstall || repairLegacy;
            if (!selfTest && !maintenance && (string.IsNullOrWhiteSpace(pipe) || string.IsNullOrWhiteSpace(stop)))
                throw new ArgumentException("--pipe is required for a controller-host session.");
            if ((installOnly ? 1 : 0) + (uninstall ? 1 : 0) + (repairLegacy ? 1 : 0) + (selfTest ? 1 : 0) + (serviceSession ? 1 : 0) > 1
                || (trustConsent && !installOnly))
                throw new ArgumentException("Choose one operation. Certificate approval applies only to installation.");
            if (!CompatibleProfiles.TryGetValue(profile, out var compatibleProfile))
                throw new ArgumentException("Unsupported controller profile.");
            if (!selfTest && !maintenance && (!ValidPipeName(pipe) || string.IsNullOrWhiteSpace(status)
                || Path.GetFileName(stop) != "session-" + pipe![20..] + ".stop"
                || !Path.GetDirectoryName(Path.GetFullPath(stop!))!.Equals(Path.GetDirectoryName(Path.GetFullPath(status!)), StringComparison.OrdinalIgnoreCase)))
                throw new ArgumentException("Controller session identifiers do not match their generated operation.");
            return new Options
            {
                PipeName = pipe,
                Profile = compatibleProfile,
                StatusFile = status,
                StopFile = stop,
                InstallOnly = installOnly,
                MachineTrustConsent = trustConsent,
                Uninstall = uninstall,
                RepairLegacy = repairLegacy,
                SelfTest = selfTest,
                ServiceSession = serviceSession,
            };
        }
    }
}
