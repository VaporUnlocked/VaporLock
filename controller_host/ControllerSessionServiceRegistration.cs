using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Win32.SafeHandles;

namespace VaporLockControllerHost;

internal sealed record ControllerServiceDeployment(string Image, string UserSid, string? PreviousImage = null)
{
    internal string Command => $"\"{Image}\" --session-service";
}

// The approved service can start only the protected controller host. Its ACL
// gives the approved account start/query access and no configuration access.
internal static class ControllerSessionServiceRegistration
{
    internal const string Name = "VaporLockControllerBridge";
    private const string Journal = "session-service.json";
    private const string HostName = "VaporLockControllerHost.exe";
    private const uint QueryStatus = 4, Start = 16;

    internal static void Install(ControllerProtectedStorage storage)
    {
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User ?? throw new IOException("Windows could not identify the approved controller user.");
        using var manager = Manager(3);
        using var existing = OpenServiceW(manager, Name, 0xf01ff);
        var openError = Marshal.GetLastWin32Error();
        var previous = storage.ReadJournal<ControllerServiceDeployment>(Journal);
        string? installedImage = null;
        if (!existing.IsInvalid)
        {
            installedImage = VerifyOwned(existing, previous, storage);
            if (ReadStatus(existing).State != 1)
                throw new IOException("Stop the controller session before repairing its Windows service.");
        }
        else if (openError != 1060)
            throw new Win32Exception(openError);

        var image = StageHost(storage);
        var deployment = new ControllerServiceDeployment(image, user.Value, installedImage == image ? null : installedImage);
        storage.WriteJournal(Journal, deployment);
        if (existing.IsInvalid)
        {
            using var created = CreateServiceW(manager, Name, "VaporLock Controller Bridge", 0xf01ff, 0x10, 3, 1,
                deployment.Command, null, IntPtr.Zero, null, null, null);
            Check(!created.IsInvalid);
            SetOwnerAccess(created, user);
        }
        else
        {
            Check(ChangeServiceConfigW(existing, 0xffffffff, 3, 0xffffffff, deployment.Command,
                null, IntPtr.Zero, null, null, null, null));
            SetOwnerAccess(existing, user);
        }
        storage.WriteJournal(Journal, deployment with { PreviousImage = null });
    }

    internal static void Remove(ControllerProtectedStorage storage)
    {
        using var manager = Manager(1);
        using var service = OpenServiceW(manager, Name, 0x10005);
        if (service.IsInvalid)
        {
            if (Marshal.GetLastWin32Error() == 1060) return;
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        VerifyOwned(service, storage.ReadJournal<ControllerServiceDeployment>(Journal), storage);
        if (ReadStatus(service).State != 1)
            throw new IOException("Stop the controller session before removing controller support.");
        Check(DeleteService(service));
    }

    internal static ControllerServiceDeployment ReadForService(ControllerProtectedStorage storage)
    {
        var value = storage.ReadJournal<ControllerServiceDeployment>(Journal)
            ?? throw new IOException("Repair controller setup to restore its Windows service.");
        ValidateImagePath(value.Image, storage);
        if (!string.Equals(Environment.ProcessPath, value.Image, StringComparison.OrdinalIgnoreCase))
            throw new IOException("The running controller service differs from the approved installation.");
        return value;
    }

    internal static async Task<uint> StartForUserAsync(CancellationToken cancellation)
    {
        using var manager = Manager(1);
        using var service = OpenServiceW(manager, Name, Start | QueryStatus);
        if (service.IsInvalid)
            throw new IOException("Install or repair controller support under Output device to approve the Windows service for this account.");
        while (ReadStatus(service).State == 3)
            await Task.Delay(100, cancellation);
        if (!StartServiceW(service, 0, IntPtr.Zero) && Marshal.GetLastWin32Error() != 1056)
            throw new Win32Exception(Marshal.GetLastWin32Error(), "Windows could not start the approved controller service.");
        for (;;)
        {
            var status = ReadStatus(service);
            if (status.State == 4 && status.ProcessId != 0) return status.ProcessId;
            if (status.State == 1)
                throw new IOException("The controller service stopped while starting. Repair controller setup under Output device.");
            await Task.Delay(100, cancellation);
        }
    }

    private static string StageHost(ControllerProtectedStorage storage)
    {
        var source = AppContext.BaseDirectory;
        using var receiptFile = File.OpenRead(Path.Combine(source, "CONTROLLER_BUILD.json"));
        var receipt = ControllerProtectedStorage.ReadBytes(receiptFile, 128 * 1024);
        var manifest = JsonSerializer.Deserialize<BuildReceipt>(receipt);
        if (manifest is not { Schema: 1, Files.Length: > 0 and <= 512 })
            throw new IOException("Build the controller host with the release builder before installing its Windows service.");
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var directory = storage.CreateChild("host-" + Convert.ToHexStringLower(SHA256.HashData(receipt)));
        foreach (var file in manifest.Files)
        {
            var name = file.Path;
            if (name != HostName && name != "VaporLockControllerHost.deps.json" && name != "VaporLockControllerHost.runtimeconfig.json"
                && !System.Text.RegularExpressions.Regex.IsMatch(name, @"\A[a-zA-Z0-9_.-]+\.dll\z")) continue;
            if (!names.Add(name) || file.Hash is not { Length: 64 } || !file.Hash.All(Uri.IsHexDigit))
                throw new IOException("The controller host build receipt contains an invalid runtime entry.");
            var target = Path.Combine(directory, name);
            if (!File.Exists(target))
            {
                var input = Path.Combine(source, name);
                if ((File.GetAttributes(input) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("A linked controller service runtime file was rejected.");
                using var stream = File.OpenRead(input);
                if (stream.Length is <= 0 or > (256 * 1024 * 1024) || ControllerStagedPayload.Digest(stream) != file.Hash)
                    throw new CryptographicException("A controller service runtime file differs from the build receipt.");
                stream.Position = 0;
                var temporary = Path.Combine(storage.Root, "host-stage-" + Guid.NewGuid().ToString("N"));
                try
                {
                    using (var output = storage.CreateOutput(temporary))
                    {
                        stream.CopyTo(output);
                        output.Flush(true);
                    }
                    File.Move(temporary, target);
                }
                finally { File.Delete(temporary); }
            }
            using var held = storage.HoldInput(target);
            if (ControllerStagedPayload.Digest(held) != file.Hash)
                throw new CryptographicException("A protected controller service runtime file differs from the build receipt.");
        }
        if (!new[] { HostName, "VaporLockControllerHost.dll", "VaporLockControllerHost.deps.json",
            "VaporLockControllerHost.runtimeconfig.json", "hostfxr.dll", "hostpolicy.dll", "coreclr.dll",
            "HIDMaestro.VaporLock.Integration.dll", "HIDMaestro.Core.dll" }.All(names.Contains))
            throw new IOException("The controller service needs the complete self-contained controller host.");
        if (!Directory.EnumerateFiles(directory).Select(Path.GetFileName).ToHashSet(StringComparer.OrdinalIgnoreCase).SetEquals(names)
            || Directory.EnumerateDirectories(directory).Any())
            throw new IOException("Unexpected content was found in the controller service runtime.");
        return Path.Combine(directory, HostName);
    }

    private static void ValidateImagePath(string image, ControllerProtectedStorage storage)
    {
        var directory = Path.GetDirectoryName(image);
        if (directory is null || !string.Equals(Path.GetDirectoryName(directory), storage.Root, StringComparison.OrdinalIgnoreCase)
            || Path.GetFileName(image) != HostName
            || !System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(directory), @"\Ahost-[0-9a-f]{64}\z"))
            throw new IOException("The approved controller service path is invalid.");
        using var input = storage.HoldInput(image);
    }

    private static string VerifyOwned(ServiceHandle service, ControllerServiceDeployment? deployment, ControllerProtectedStorage storage)
    {
        if (deployment is null)
            throw new IOException("A Windows service with this controller name already exists. Its configuration was preserved.");
        ValidateImagePath(deployment.Image, storage);
        QueryServiceConfigW(service, IntPtr.Zero, 0, out var needed);
        if (needed is < 1 or > 32768) throw new IOException("Windows could not verify the controller service configuration.");
        var buffer = Marshal.AllocHGlobal(checked((int)needed));
        try
        {
            Check(QueryServiceConfigW(service, buffer, needed, out _));
            var config = Marshal.PtrToStructure<ServiceConfig>(buffer);
            var command = Marshal.PtrToStringUni(config.Command);
            var account = Marshal.PtrToStringUni(config.Account);
            if (config.Type != 0x10 || !string.Equals(account, "LocalSystem", StringComparison.OrdinalIgnoreCase)
                || (command != deployment.Command
                && (deployment.PreviousImage is null || command != $"\"{deployment.PreviousImage}\" --session-service")))
                throw new IOException("The existing Windows controller service differs from the approved installation.");
            var image = command == deployment.Command ? deployment.Image : deployment.PreviousImage!;
            ValidateImagePath(image, storage);
            return image;
        }
        finally { Marshal.FreeHGlobal(buffer); }
    }

    private static void SetOwnerAccess(ServiceHandle service, SecurityIdentifier user)
    {
        var security = new RawSecurityDescriptor($"O:SYG:SYD:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;LCRP;;;{user.Value})");
        var descriptor = new byte[security.BinaryLength];
        security.GetBinaryForm(descriptor, 0);
        Check(SetServiceObjectSecurity(service, 4, descriptor));
    }

    private static ServiceHandle Manager(uint access)
    {
        var handle = OpenSCManagerW(null, null, access);
        if (!handle.IsInvalid) return handle;
        var error = Marshal.GetLastWin32Error();
        handle.Dispose();
        throw new Win32Exception(error);
    }

    private static ServiceStatus ReadStatus(ServiceHandle service)
    {
        Check(QueryServiceStatusEx(service, 0, out var status, (uint)Marshal.SizeOf<ServiceStatus>(), out _));
        return status;
    }

    private static void Check(bool valid)
    {
        if (!valid) throw new Win32Exception(Marshal.GetLastWin32Error());
    }

    private sealed record BuildReceipt([property: JsonPropertyName("schema_version")] int Schema,
        [property: JsonPropertyName("files")] BuildFile[] Files);
    private sealed record BuildFile([property: JsonPropertyName("path")] string Path,
        [property: JsonPropertyName("sha256")] string Hash);
    [StructLayout(LayoutKind.Sequential)] private struct ServiceConfig
    {
        public uint Type, StartType, ErrorControl;
        public IntPtr Command, Group;
        public uint Tag;
        public IntPtr Dependencies, Account, DisplayName;
    }
    [StructLayout(LayoutKind.Sequential)] private struct ServiceStatus
    {
        public uint Type, State, Controls, Exit, ServiceExit, Checkpoint, WaitHint, ProcessId, Flags;
    }
    private sealed class ServiceHandle() : SafeHandleZeroOrMinusOneIsInvalid(true)
    {
        protected override bool ReleaseHandle() => CloseServiceHandle(handle);
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern ServiceHandle OpenSCManagerW(string? machine, string? database, uint access);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern ServiceHandle OpenServiceW(ServiceHandle manager, string name, uint access);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern ServiceHandle CreateServiceW(ServiceHandle manager, string name, string displayName, uint access, uint type,
        uint start, uint error, string command, string? group, IntPtr tag, string? dependencies, string? account, string? password);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern bool ChangeServiceConfigW(ServiceHandle service, uint type, uint start, uint error, string? command,
        string? group, IntPtr tag, string? dependencies, string? account, string? password, string? displayName);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern bool QueryServiceConfigW(ServiceHandle service, IntPtr config, uint bytes, out uint required);
    [DllImport("advapi32.dll", ExactSpelling = true, SetLastError = true)]
    private static extern bool QueryServiceStatusEx(ServiceHandle service, int info, out ServiceStatus status, uint bytes, out uint required);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern bool StartServiceW(ServiceHandle service, uint count, IntPtr args);
    [DllImport("advapi32.dll", ExactSpelling = true, SetLastError = true)]
    private static extern bool SetServiceObjectSecurity(ServiceHandle service, uint information, byte[] descriptor);
    [DllImport("advapi32.dll", ExactSpelling = true, SetLastError = true)]
    private static extern bool DeleteService(ServiceHandle service);
    [DllImport("advapi32.dll", ExactSpelling = true)]
    private static extern bool CloseServiceHandle(IntPtr handle);
}
