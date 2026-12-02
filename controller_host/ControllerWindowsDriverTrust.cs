using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Microsoft.Win32.SafeHandles;

namespace VaporLockControllerHost;

internal static class ControllerWindowsDriverTrust
{
    // Windows verifies both the publisher and the exact SHA-256 catalog entry.
    // This path uses the existing Windows trust stores as-is.
    private static readonly Guid DriverAction = new("f750e6c3-38ee-11d1-85e5-00c04fc295ee");

    internal static void VerifyMember(string catalog, FileStream member)
    {
        var action = DriverAction;
        if (!CryptCATAdminAcquireContext2(out var admin, ref action, "SHA256", IntPtr.Zero, 0))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        try
        {
            var hash = new byte[32];
            uint bytes = (uint)hash.Length;
            member.Position = 0;
            if (!CryptCATAdminCalcHashFromFileHandle2(admin, member.SafeFileHandle, ref bytes, hash, 0) || bytes != hash.Length)
                throw new CryptographicException("Windows could not hash a controller catalog member.");
            var pin = GCHandle.Alloc(hash, GCHandleType.Pinned);
            var catalogInfo = Marshal.AllocHGlobal(Marshal.SizeOf<CatalogInfo>());
            try
            {
                var entry = new CatalogInfo
                {
                    Size = (uint)Marshal.SizeOf<CatalogInfo>(), CatalogPath = catalog,
                    MemberPath = member.Name, MemberTag = Convert.ToHexString(hash),
                    Member = member.SafeFileHandle.DangerousGetHandle(),
                    Hash = pin.AddrOfPinnedObject(), HashSize = bytes, Admin = admin,
                };
                Marshal.StructureToPtr(entry, catalogInfo, false);
                var trust = new TrustData
                {
                    Size = (uint)Marshal.SizeOf<TrustData>(), UiChoice = 2, Choice = 2,
                    Info = catalogInfo, StateAction = 1, Flags = 0x1000,
                };
                try
                {
                    var result = WinVerifyTrust(new IntPtr(-1), ref action, ref trust);
                    if (result != 0)
                        throw new CryptographicException($"Windows did not trust {Path.GetFileName(member.Name)} in the supplied controller catalog (0x{result:x8}).");
                }
                finally
                {
                    trust.StateAction = 2;
                    WinVerifyTrust(new IntPtr(-1), ref action, ref trust);
                    Marshal.DestroyStructure<CatalogInfo>(catalogInfo);
                }
            }
            finally { Marshal.FreeHGlobal(catalogInfo); pin.Free(); }
        }
        finally { CryptCATAdminReleaseContext(admin, 0); }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct CatalogInfo
    {
        public uint Size, Version;
        public string CatalogPath, MemberTag, MemberPath;
        public IntPtr Member, Hash;
        public uint HashSize;
        public IntPtr Context, Admin;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct TrustData
    {
        public uint Size;
        public IntPtr PolicyData, SipData;
        public uint UiChoice, RevocationChecks, Choice;
        public IntPtr Info;
        public uint StateAction;
        public IntPtr StateData, Url;
        public uint Flags, UiContext;
        public IntPtr SignatureSettings;
    }

    [DllImport("wintrust.dll", ExactSpelling = true)]
    private static extern int WinVerifyTrust(IntPtr window, ref Guid action, ref TrustData data);
    [DllImport("wintrust.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern bool CryptCATAdminAcquireContext2(out IntPtr admin, ref Guid action, string algorithm, IntPtr policy, uint flags);
    [DllImport("wintrust.dll", ExactSpelling = true, SetLastError = true)]
    private static extern bool CryptCATAdminCalcHashFromFileHandle2(IntPtr admin, SafeFileHandle file, ref uint bytes, byte[] hash, uint flags);
    [DllImport("wintrust.dll", ExactSpelling = true)]
    private static extern bool CryptCATAdminReleaseContext(IntPtr admin, uint flags);
}
