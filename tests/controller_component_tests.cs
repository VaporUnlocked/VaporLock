using System.IO.Pipes;
using System.Security.Cryptography;
using System.Security.Principal;
using Microsoft.Win32;
using VaporLockControllerHost;

static void Require(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
}

static void Refuses<T>(Action action) where T : Exception
{
    try { action(); }
    catch (T) { return; }
    throw new InvalidOperationException($"Expected {typeof(T).Name}.");
}

var commonIdentity = new ControllerSlotIdentity(1, 1, 0, 0xffff, 255, 255, -1, -1, -1, -1);
var physical = new ControllerSlotSnapshot(commonIdentity, 6449, true);
var virtualPad = new ControllerSlotSnapshot(commonIdentity, 1, true);
Require(ControllerXInputSlots.IdentifyAttachment([physical, null, null, null], [virtualPad, physical, null, null]) == 0,
    "The new device was misidentified after Windows moved the identical physical controller.");
Require(ControllerXInputSlots.IdentifyAttachment([physical, null, null, null],
    [physical with { Packet = 6450, Neutral = false }, virtualPad, null, null]) == 1,
    "Moving the physical pad did not distinguish the paused virtual controller.");
Require(ControllerXInputSlots.IdentifyAttachment([physical, null, null, null], [physical, physical, null, null]) is null,
    "An ambiguous controller pair was treated as a verified virtual slot.");
Require(ControllerXInputSlots.IdentifyAttachment([physical, null, null, null], [virtualPad, null, null, null]) is null,
    "Replacing a controller was treated as a new attachment.");

var testKey = @"Software\VaporLockControllerTest-" + Guid.NewGuid().ToString("N");
const string manifestName = "InstalledManifestSha256";
var hash = new string('a', 64);
try
{
    using var parent = Registry.CurrentUser.CreateSubKey(testKey);
    Require(!ControllerLegacyRepair.ArchiveMarker(parent, () => throw new Exception()), "Missing registry key should be a no-op.");
    using (var old = parent.CreateSubKey("HIDMaestro"))
    {
        old.SetValue(manifestName, hash);
        using (old.CreateSubKey("Controller0")) { }
    }
    Refuses<IOException>(() => ControllerLegacyRepair.ArchiveMarker(parent, () => { }));
    using (var old = parent.OpenSubKey("HIDMaestro", writable: true)!)
    {
        Require(old.SubKeyCount == 1, "A controller slot was removed.");
        old.DeleteSubKey("Controller0");
        old.SetValue(manifestName, "malformed");
    }
    Refuses<IOException>(() => ControllerLegacyRepair.ArchiveMarker(parent, () => { }));
    using (var old = parent.OpenSubKey("HIDMaestro", writable: true)!)
        old.SetValue(manifestName, hash);
    Refuses<IOException>(() => ControllerLegacyRepair.ArchiveMarker(parent, () => throw new IOException("Connected device")));
    using (var old = parent.OpenSubKey("HIDMaestro")!)
        Require((string?)old.GetValue(manifestName) == hash, "Conflicting driver state altered setup.");
    Require(ControllerLegacyRepair.ArchiveMarker(parent, () => { }), "Legacy marker blocked repair.");
    var archive = parent.GetSubKeyNames().Single();
    Require(archive.StartsWith("VaporLock-HIDMaestro-backup-", StringComparison.Ordinal), "Legacy marker was not archived.");
    using (var old = parent.OpenSubKey(archive)!)
        Require((string?)old.GetValue(manifestName) == hash, "Backup bytes differ.");
    Require(!ControllerLegacyRepair.ArchiveMarker(parent, () => throw new Exception()), "Repair should be safe to retry.");
}
finally { Registry.CurrentUser.DeleteSubKeyTree(testKey, throwOnMissingSubKey: false); }
Console.WriteLine("Registry repair verified with a real, isolated Windows registry key.");

using (var platform = new SignedSetupFixture())
{
    var install = new ControllerComponentTransaction(platform);
    var record = install.Install(machineTrustConsent: false);
    Require(record.WindowsSigned && record.Phase == "installed" && record.Packages.Count == 2, "Signed installation did not register both packages.");
    Require(record.Trust.Count == 0 && record.KeyName == "", "Signed setup touched local signing.");
    Require(install.Install(machineTrustConsent: false) == record, "Signed repair did not reuse installed packages.");
    install.Remove();
    Require(record.Phase == "removed" && record.Packages.Count == 0, "Signed removal did not complete.");
}
Console.WriteLine("Signed transaction verified against a fixture that rejects local signing and trust changes.");

using (var identity = WindowsIdentity.GetCurrent())
using (var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(8)))
{
    var pipeName = "VaporLockTests-" + Guid.NewGuid().ToString("N");
    using var server = ControllerSessionService.CreateLocalPipe(pipeName, identity.User!);
    using var client = new NamedPipeClientStream(".", pipeName, PipeAccessRights.ReadWrite | PipeAccessRights.Synchronize,
        PipeOptions.Asynchronous, TokenImpersonationLevel.Identification, HandleInheritability.None);
    await Task.WhenAll(server.WaitForConnectionAsync(deadline.Token), client.ConnectAsync(deadline.Token));
    await ControllerSessionService.WriteAsync(client, new ControllerServiceRequest("test", "xbox-one-s"), deadline.Token);
    var request = await ControllerSessionService.ReadAsync<ControllerServiceRequest>(server, deadline.Token);
    Require(request.Pipe == "test" && request.Profile == "xbox-one-s", "The broker request did not round trip.");
    server.RunAsClient(() =>
    {
        using var caller = WindowsIdentity.GetCurrent(true);
        Require(caller?.User == identity.User, "Windows could not identify the connected user.");
    });
    await ControllerSessionService.WriteAsync(server, new ControllerServiceEvent("ready", "Local test"), deadline.Token);
    var status = await ControllerSessionService.ReadAsync<ControllerServiceEvent>(client, deadline.Token);
    Require(status.State == "ready", "The broker status did not round trip.");
    Require(!status.ConfirmsSignedUsb(request, true), "A legacy ready message verified a signed session.");
    var signed = new ControllerServiceEvent("ready", "Neutral frame accepted", true, request.Pipe, request.Profile);
    await ControllerSessionService.WriteAsync(server, signed, deadline.Token);
    var signedReply = await ControllerSessionService.ReadAsync<ControllerServiceEvent>(client, deadline.Token);
    Require(signedReply.ConfirmsSignedUsb(request, true), "The service lost the current signed USB route.");
    Require(!signedReply.ConfirmsSignedUsb(request with { Pipe = "different" }, true)
        && !signedReply.ConfirmsSignedUsb(request with { Profile = "different" }, true)
        && !signedReply.ConfirmsSignedUsb(request, false)
        && !(signedReply with { State = "installed" }).ConfirmsSignedUsb(request, true),
        "Signed readiness escaped its live service session.");
    var legacy = System.Text.Json.JsonSerializer.Deserialize<ControllerServiceEvent>(
        """{"State":"ready","Message":"Signed transport is installed."}""")!;
    Require(!legacy.ConfirmsSignedUsb(request, true), "A message string proved transport identity.");
    foreach (var (sessionState, service, route, expected) in new[] {
        ("ready",true,true,true), ("ready",true,false,false), ("ready",false,true,false),
        ("creating",true,true,false), ("installed",true,true,false), ("stopped",true,true,false) }) {
        using var json = System.Text.Json.JsonDocument.Parse(
            VaporLockControllerHost.Program.SerializeStatus(sessionState, "Xbox One", 1, request.Profile, service, route));
        Require(json.RootElement.GetProperty("signed_usb_transport").GetBoolean() == expected,
            "Published signed USB evidence was not a session-bound boolean.");
    }
    using var oversized = new MemoryStream(BitConverter.GetBytes(4097));
    Refuses<InvalidDataException>(() => ControllerSessionService.ReadAsync<ControllerServiceRequest>(oversized, deadline.Token).GetAwaiter().GetResult());
}
Console.WriteLine("Local service pipe tested with a standard Windows token and bounded messages.");

if (args.Length == 2)
{
    using var member = File.OpenRead(args[1]);
    ControllerWindowsDriverTrust.VerifyMember(args[0], member);
    using var changed = new FileStream(Path.GetTempFileName(), FileMode.Open, FileAccess.ReadWrite, FileShare.Read, 4096, FileOptions.DeleteOnClose);
    changed.WriteByte(42);
    changed.Flush();
    Refuses<CryptographicException>(() => ControllerWindowsDriverTrust.VerifyMember(args[0], changed));
    Console.WriteLine("Windows accepted a genuine signed catalog member and rejected unrelated bytes.");
}

sealed class SignedSetupFixture : IControllerComponentPlatform
{
    private ControllerComponentRecord? record;
    public bool HasWindowsSignedPayload => true;
    public ControllerComponentRecord? Read() => record;
    public void Save(ControllerComponentRecord value) => record = value;
    public void RefuseForeignState(ControllerComponentRecord? own) { }
    public void ReconcileOwnedRuntime(ControllerComponentRecord own, bool retireConfiguration) { }
    public void PreparePayloadTools() => throw new InvalidOperationException("Signed setup used developer tools.");
    public ControllerSignerProof PrepareSigner(ControllerComponentRecord own) => throw new InvalidOperationException("A local key was created.");
    public ControllerPayloadProof BuildAndVerifyPayload(ControllerComponentRecord own)
        => new("fixture", ControllerSignedPayload.Members.ToDictionary(name => name, _ => new string('a', 64)));
    public bool TrustPresent(string store, ControllerComponentRecord own) => throw new InvalidOperationException("Local trust was queried.");
    public void AddTrust(string store, ControllerComponentRecord own) => throw new InvalidOperationException("Local trust was added.");
    public ControllerPackageEntry ImportPackage(string original, ControllerComponentRecord own)
        => new(original, $"oem{own.Packages.Count + 1}.inf", "fixture", "inf", "driver", "catalog", true, false);
    public void VerifyPackage(ControllerPackageEntry package, ControllerComponentRecord own) { }
    public void RemoveOwnedDevice(ControllerDeviceEntry device, ControllerComponentRecord own) => throw new InvalidOperationException();
    public void RemoveOwnedPackage(ControllerPackageEntry package, ControllerComponentRecord own) { }
    public bool CanRemoveTrust(ControllerComponentRecord own) => own.Packages.Count == 0;
    public void RemoveOwnedTrust(string store, ControllerComponentRecord own) => throw new InvalidOperationException("Local trust was removed.");
    public void RemoveOwnedKeyAndPersonalCertificate(ControllerComponentRecord own) => throw new InvalidOperationException("Local key removal ran.");
    public void Dispose() { }
}
