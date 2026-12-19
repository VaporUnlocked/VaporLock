using System.Buffers.Binary;
using System.ComponentModel;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;

namespace VaporLockControllerHost;

internal sealed record ControllerServiceRequest(string Pipe, string Profile);
internal sealed record ControllerServiceEvent(string State, string Message, bool SignedUsb = false,
    string? SessionPipe = null, string? Profile = null)
{
    internal bool ConfirmsSignedUsb(ControllerServiceRequest request, bool sessionCurrent)
        => sessionCurrent && State == "ready" && SignedUsb && SessionPipe == request.Pipe && Profile == request.Profile;
}

internal static class ControllerSessionService
{
    private const string ControlPipe = "VaporLock.ControllerBridge.Control.v1";
    private const int MessageLimit = 4096;

    internal static async Task ServeAsync(
        Func<ControllerServiceRequest, SecurityIdentifier, Action<string, string, bool>, CancellationToken, Task> session,
        CancellationToken stopping)
    {
        using var storage = new ControllerProtectedStorage();
        var deployment = ControllerSessionServiceRegistration.ReadForService(storage);
        var user = new SecurityIdentifier(deployment.UserSid);
        using var pipe = CreateLocalPipe(ControlPipe, user);
        using (var connect = CancellationTokenSource.CreateLinkedTokenSource(stopping))
        {
            connect.CancelAfter(TimeSpan.FromSeconds(20));
            try { await pipe.WaitForConnectionAsync(connect.Token); }
            catch (OperationCanceledException) when (!stopping.IsCancellationRequested) { return; }
        }
        using var lifetime = CancellationTokenSource.CreateLinkedTokenSource(stopping);
        using var handshake = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
        handshake.CancelAfter(TimeSpan.FromSeconds(3));
        var request = await ReadAsync<ControllerServiceRequest>(pipe, handshake.Token);
        var authorized = false;
        pipe.RunAsClient(() =>
        {
            using var client = WindowsIdentity.GetCurrent(true);
            authorized = client?.User == user;
        });
        if (!authorized || !GetNamedPipeClientSessionId(pipe.SafePipeHandle, out var clientSession) || clientSession == 0)
            throw new UnauthorizedAccessException("The controller service accepts requests from the approved signed-in account.");
        var disconnected = WatchClientAsync(pipe, lifetime);
        try
        {
            await session(request, user, Report, lifetime.Token);
            Report("stopped", "The virtual controller was removed.");
        }
        catch (Exception error)
        {
            if (pipe.IsConnected) Report("failed", error.Message);
        }
        finally
        {
            lifetime.Cancel();
            await disconnected;
        }

        void Report(string state, string message, bool signedUsb = false)
        {
            using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(2));
            WriteAsync(pipe, new ControllerServiceEvent(state, message, signedUsb && state == "ready",
                request.Pipe, request.Profile), deadline.Token).GetAwaiter().GetResult();
        }
    }

    internal static async Task RunClientAsync(ControllerServiceRequest request, string stopFile,
        Func<ControllerServiceEvent, Func<bool>, Task> update)
    {
        using var startup = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        using var pipe = await ConnectAsync(startup.Token);
        await WriteAsync(pipe, request, startup.Token);
        using var lifetime = new CancellationTokenSource();
        var stop = WatchStopAsync(pipe, stopFile, lifetime.Token);
        var ready = false;
        try
        {
            while (true)
            {
                var status = await ReadAsync<ControllerServiceEvent>(pipe, ready ? lifetime.Token : startup.Token);
                // Slot identification happens on the client and may take seconds.
                // Recheck the authenticated pipe afterwards: a later service event
                // or disconnect supersedes its earlier "ready" report.
                await update(status, () => !File.Exists(stopFile) && pipe.IsConnected &&
                    PeekNamedPipe(pipe.SafePipeHandle, IntPtr.Zero, 0, IntPtr.Zero, out var queued, IntPtr.Zero)
                    && queued == 0);
                if (status.State is "stopped" or "failed") return;
                if (status.State == "ready") ready = true;
            }
        }
        finally
        {
            lifetime.Cancel();
            try { await stop; }
            catch (OperationCanceledException) when (lifetime.IsCancellationRequested) { }
        }
    }

    private static async Task<NamedPipeClientStream> ConnectAsync(CancellationToken cancellation)
    {
        // A preceding session can be finishing teardown after its client exits.
        // Recheck the SCM and reconnect until the single service slot is free.
        for (;;)
        {
            var servicePid = await ControllerSessionServiceRegistration.StartForUserAsync(cancellation);
            var pipe = new NamedPipeClientStream(".", ControlPipe,
                PipeAccessRights.ReadWrite | PipeAccessRights.Synchronize, PipeOptions.Asynchronous,
                TokenImpersonationLevel.Identification, HandleInheritability.None);
            try
            {
                await pipe.ConnectAsync(750, cancellation);
                if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle, out var pid) || pid != servicePid)
                    throw new IOException("Windows could not verify the controller service connection.");
                return pipe;
            }
            catch (TimeoutException) { pipe.Dispose(); }
            catch { pipe.Dispose(); throw; }
        }
    }

    internal static NamedPipeServerStream CreateLocalPipe(string name, SecurityIdentifier user, bool engineFrames = false)
    {
        // A single native pipe instance prevents a competing server using this name.
        // The approved client can send input. The service owns the ACL.
        // Both channels use the same duplex access check. The native engine
        // additionally opens its pipe with GENERIC_WRITE.
        var access = engineFrames ? 0x12019f : 0x12019b;
        using var identity = WindowsIdentity.GetCurrent();
        var owner = identity.User ?? throw new UnauthorizedAccessException("Windows could not identify the controller pipe owner.");
        var descriptor = new RawSecurityDescriptor($"O:{owner.Value}D:P(D;;GA;;;NU)(A;;GA;;;{owner.Value})(A;;0x{access:x};;;{user.Value})");
        var bytes = new byte[descriptor.BinaryLength];
        descriptor.GetBinaryForm(bytes, 0);
        var pin = GCHandle.Alloc(bytes, GCHandleType.Pinned);
        try
        {
            var attributes = new SecurityAttributes { Length = Marshal.SizeOf<SecurityAttributes>(), Descriptor = pin.AddrOfPinnedObject() };
            const uint openMode = 0x40080003u; // overlapped, first instance, duplex
            var handle = CreateNamedPipeW(@"\\.\pipe\" + name, openMode, 8, 1, 4096, 4096, 0, ref attributes);
            if (!handle.IsInvalid)
            {
                try { return new NamedPipeServerStream(PipeDirection.InOut, true, false, handle); }
                catch { handle.Dispose(); throw; }
            }
            var error = Marshal.GetLastWin32Error();
            handle.Dispose();
            throw new Win32Exception(error, "Windows could not open the local controller pipe.");
        }
        finally { pin.Free(); }
    }

    internal static async Task<T> ReadAsync<T>(Stream stream, CancellationToken cancellation)
    {
        var header = new byte[4];
        await stream.ReadExactlyAsync(header, cancellation);
        var length = BinaryPrimitives.ReadInt32LittleEndian(header);
        if (length is < 1 or > MessageLimit) throw new InvalidDataException("The controller service message has an invalid length.");
        var message = new byte[length];
        await stream.ReadExactlyAsync(message, cancellation);
        return JsonSerializer.Deserialize<T>(message) ?? throw new InvalidDataException("The controller service message is empty.");
    }

    internal static async Task WriteAsync<T>(Stream stream, T value, CancellationToken cancellation)
    {
        var data = JsonSerializer.SerializeToUtf8Bytes(value);
        if (data.Length > MessageLimit) throw new InvalidDataException("The controller service message is too large.");
        var packet = new byte[data.Length + 4];
        BinaryPrimitives.WriteInt32LittleEndian(packet, data.Length);
        data.CopyTo(packet, 4);
        await stream.WriteAsync(packet, cancellation);
    }

    private static async Task WatchClientAsync(Stream pipe, CancellationTokenSource lifetime)
    {
        try { _ = await pipe.ReadAsync(new byte[1], lifetime.Token); }
        catch (OperationCanceledException) when (lifetime.IsCancellationRequested) { }
        catch (IOException) { }
        finally { lifetime.Cancel(); }
    }

    private static async Task WatchStopAsync(Stream pipe, string stopFile, CancellationToken lifetime)
    {
        while (!File.Exists(stopFile))
            await Task.Delay(100, lifetime);
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(lifetime);
        timeout.CancelAfter(TimeSpan.FromSeconds(2));
        await pipe.WriteAsync(new byte[1], timeout.Token);
    }

    [StructLayout(LayoutKind.Sequential)] private struct SecurityAttributes
    { public int Length; public IntPtr Descriptor; public int Inherit; }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern SafePipeHandle CreateNamedPipeW(string name, uint access, uint mode, uint instances,
        uint output, uint input, uint timeout, ref SecurityAttributes security);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetNamedPipeClientSessionId(SafePipeHandle pipe, out uint session);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetNamedPipeServerProcessId(SafePipeHandle pipe, out uint pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool PeekNamedPipe(SafePipeHandle pipe, IntPtr buffer, uint size,
        IntPtr read, out uint available, IntPtr remaining);
}
