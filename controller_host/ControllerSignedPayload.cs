using System.Reflection;
using System.Security.Cryptography;

namespace VaporLockControllerHost;

internal static class ControllerSignedPayload
{
    internal static readonly string[] Members = {
        "hidmaestro.inf", "hidmaestro_xusb.inf", "hidmaestro.cat", "hidmaestro_xusb.cat",
        "HIDMaestro.dll", "HMXInput.dll",
    };
    private const string ResourcePrefix = "VaporLock.SignedController.";
    internal static bool Embedded => Assembly.GetExecutingAssembly().GetManifestResourceNames()
        .Any(name => name.StartsWith(ResourcePrefix, StringComparison.Ordinal));

    internal static ControllerPayloadProof Stage(ControllerProtectedStorage storage, ControllerComponentRecord record,
        Action<ControllerComponentRecord> save)
    {
        var name = "payload-" + Guid.NewGuid().ToString("N");
        record.PayloadDirectory = Path.Combine(storage.Root, name);
        save(record);
        var directory = storage.CreateChild(name);
        var hashes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var file in Members)
        {
            using var output = storage.CreateOutput(Path.Combine(directory, file));
            CopyMember(file, output);
            output.Flush(true);
        }
        var helper = ControllerResources.Files.Single(resource => resource.FileName == "hmswd.exe");
        using (var input = Assembly.GetExecutingAssembly().GetManifestResourceStream(helper.Name)
            ?? throw new IOException("The controller's Windows device helper is missing."))
        using (var output = storage.CreateOutput(Path.Combine(directory, helper.FileName)))
        {
            input.CopyTo(output);
            output.Flush(true);
        }
        foreach (var file in Members)
        {
            using var input = storage.HoldInput(Path.Combine(directory, file));
            hashes.Add(file, ControllerStagedPayload.Digest(input));
        }
        return new(directory, hashes);
    }

    internal static void VerifyEmbedded()
    {
        var directory = Directory.CreateTempSubdirectory("vaporlock-signed-driver-check-");
        try
        {
            foreach (var name in Members)
            {
                using var output = File.Open(Path.Combine(directory.FullName, name), FileMode.CreateNew);
                CopyMember(name, output);
            }
            Verify("hidmaestro", "HIDMaestro.dll");
            Verify("hidmaestro_xusb", "HMXInput.dll");
        }
        finally { directory.Delete(recursive: true); }

        void Verify(string stem, string driver)
        {
            using var inf = File.OpenRead(Path.Combine(directory.FullName, stem + ".inf"));
            using var image = File.OpenRead(Path.Combine(directory.FullName, driver));
            using var catalog = File.OpenRead(Path.Combine(directory.FullName, stem + ".cat"));
            VerifyPackage(catalog.Name, image, inf);
        }
    }

    private static void CopyMember(string file, Stream destination)
    {
        using var input = Assembly.GetExecutingAssembly().GetManifestResourceStream(ResourcePrefix + file)
            ?? throw new IOException("The bundled signed controller packages are incomplete.");
        if (input.Length is <= 0 or > (16 * 1024 * 1024))
            throw new IOException("A bundled signed controller file has an unexpected size.");
        input.CopyTo(destination);
    }

    internal static void VerifyPackage(string catalog, FileStream driver, FileStream inf)
    {
        var expected = ControllerResources.Files.Single(resource =>
            resource.FileName.Equals(Path.GetFileName(inf.Name), StringComparison.OrdinalIgnoreCase));
        if (ControllerStagedPayload.Digest(inf) != expected.SHA256)
            throw new CryptographicException("The signed controller INF differs from the pinned device configuration.");
        ControllerWindowsDriverTrust.VerifyMember(catalog, inf);
        ControllerWindowsDriverTrust.VerifyMember(catalog, driver);
    }
}
