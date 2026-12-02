extern alias usb;

using System.Security.Cryptography;
using Usb = usb::HIDMaestro;

namespace VaporLockControllerHost;

internal static class ControllerUsbTransport
{
    private const string ApprovalJournal = "signed-usb-transport.json";
    private const string ResourcePrefix = "HIDMaestro.Usbip.x64.";
    internal const string Inf = "usbip2_ude.inf";
    internal const string Binary = "usbip2_ude.sys";
    internal const string Catalog = "usbip2_ude.cat";

    private static readonly Dictionary<string, string> Hashes = new(StringComparer.OrdinalIgnoreCase)
    {
        [Inf] = "1ae9e8dc497929de1a6be1291ae1dca6a19e7fd6c0351e8c266f65dd91f15073",
        [Binary] = "abd4fc43dce40e027e4acc884cbfe92433e026206f6565c5ee5284a39441169a",
        [Catalog] = "84dd6cc5985857adf1514a9ee202210ff3ee1384c9be40fd49d6810e23e25f3a",
    };

    internal static bool Approved(ControllerProtectedStorage storage)
        => storage.ReadJournal<TransportApproval>(ApprovalJournal)?.Enabled == true;

    internal static void Approve(ControllerProtectedStorage storage, bool enabled)
        => storage.WriteJournal(ApprovalJournal, new TransportApproval(enabled));

    internal static void Install()
    {
        VerifyEmbedded();
        using var context = new Usb.HMContext(Usb.HMBackend.Usbip);
        // Check the driver store before asking the upstream installer to act.
        // A different shared USB/IP transport must be serviced by its owner.
        var alreadyStaged = ControllerWindowsPackages.VerifyUsbTransport();
        if (!alreadyStaged || !context.IsDriverInstalled)
            context.InstallDriver();
        if (!ControllerWindowsPackages.VerifyUsbTransport() || !context.IsDriverInstalled)
            throw new IOException("Windows has not started the signed Xbox One transport. Repair controller setup and restart Windows if requested.");
    }

    internal static void AssertInstalled(Usb.HMContext context)
    {
        if (!ControllerWindowsPackages.VerifyUsbTransport() || !context.IsDriverInstalled)
            throw new IOException("Install or repair the signed Xbox One transport in Movement > Output device.");
    }

    internal static Usb.HMProfile Resolve(Usb.HMContext context, string id)
    {
        var usbId = id == "vapor-lock-xbox-one-windows" ? "xbox-one-original" : id;
        return context.GetProfile(usbId)
            ?? throw new InvalidOperationException($"The signed transport is missing Xbox controller profile '{usbId}'.");
    }

    internal static void VerifyEmbedded()
    {
        var output = Directory.CreateTempSubdirectory("vaporlock-usb-driver-check-");
        try
        {
            foreach (var member in Hashes.Keys)
            {
                using var embedded = typeof(Usb.HMContext).Assembly.GetManifestResourceStream(ResourcePrefix + member)
                    ?? throw new IOException("A bundled Xbox One transport file is missing.");
                if (embedded.Length is <= 0 or > (16 * 1024 * 1024))
                    throw new IOException("A bundled Xbox One transport file has an unexpected size.");
                using var file = File.Open(Path.Combine(output.FullName, member), FileMode.CreateNew);
                embedded.CopyTo(file);
            }
            using var inf = File.OpenRead(Path.Combine(output.FullName, Inf));
            using var driver = File.OpenRead(Path.Combine(output.FullName, Binary));
            using var catalog = File.OpenRead(Path.Combine(output.FullName, Catalog));
            VerifyPackage(inf, driver, catalog);
        }
        finally { output.Delete(recursive: true); }
    }

    internal static void VerifyPackage(FileStream inf, FileStream binary, FileStream catalog)
    {
        foreach (var member in new[] { inf, binary, catalog })
            if (ControllerStagedPayload.Digest(member) != Hashes[Path.GetFileName(member.Name)])
                throw new CryptographicException("An existing USB/IP driver differs from the Windows-signed version bundled with VaporLock. Its setup was preserved.");
        ControllerWindowsDriverTrust.VerifyMember(catalog.Name, inf);
        ControllerWindowsDriverTrust.VerifyMember(catalog.Name, binary);
    }

    private sealed record TransportApproval(bool Enabled);
}
