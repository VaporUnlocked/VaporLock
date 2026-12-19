using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace VaporLockControllerHost;

internal static class ControllerLegacyRepair
{
    private const string ConfigurationKey = "HIDMaestro";
    private const string ManifestValue = "InstalledManifestSha256";

    internal static bool ArchiveMarker(RegistryKey software, Action assertNoInstalledDevices)
    {
        // Open the key itself, including a possible registry link. A link or
        // unknown value fails the marker-only check and is left in place.
        const int openLink = 8;
        const int readWriteDelete = 0x3001f;
        var error = RegOpenKeyExW(software.Handle, ConfigurationKey, openLink, readWriteDelete, out var handle);
        using (handle)
        {
            if (error == 2) return false;
            if (error != 0) throw new Win32Exception(error);
            using var key = RegistryKey.FromHandle(handle, software.View);
            var manifest = ReadMarker(key);
            assertNoInstalledDevices();
            if (ReadMarker(key) != manifest)
                throw new IOException("The old controller configuration changed during repair. Try again after closing other controller tools.");

            var backup = "VaporLock-HIDMaestro-backup-" + Guid.NewGuid().ToString("N");
            error = RegRenameKey(handle, null, backup);
            if (error != 0) throw new Win32Exception(error, "Windows could not archive the old controller setup marker.");
            try
            {
                if (ReadMarker(key) != manifest)
                    throw new IOException("The old controller configuration changed during repair.");
            }
            catch (IOException cause)
            {
                if (RegRenameKey(handle, null, ConfigurationKey) != 0)
                    throw new IOException($"The previous controller configuration is preserved under SOFTWARE\\{backup}. Windows could not restore its original name.", cause);
                throw;
            }
            return true;
        }
    }

    private static string ReadMarker(RegistryKey key)
    {
        var values = key.GetValueNames();
        if (key.SubKeyCount != 0 || values.Length != 1
            || !values[0].Equals(ManifestValue, StringComparison.OrdinalIgnoreCase)
            || key.GetValueKind(ManifestValue) != RegistryValueKind.String
            || key.GetValue(ManifestValue) is not string { Length: 64 } manifest
            || !manifest.All(Uri.IsHexDigit))
            throw new IOException("The old controller key contains more than a setup marker. Remove the other HIDMaestro installation using its own setup tools before retrying.");
        return manifest;
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int RegOpenKeyExW(SafeRegistryHandle parent, string name, int options, int access, out SafeRegistryHandle result);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int RegRenameKey(SafeRegistryHandle key, string? subkey, string replacement);
}
