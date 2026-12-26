// SPDX-License-Identifier: AGPL-3.0-only
// Build host only. No private key is embedded in ShopNote.
using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;

internal static class SignUpdate
{
    static void Main(string[] args)
    {
        string key = args[1], pub = args[2];
        using (var rsa = new RSACryptoServiceProvider(3072, new CspParameters(24) {
            Flags = CspProviderFlags.CreateEphemeralKey
        })) {
            if (args[0] == "init") {
                if (File.Exists(pub) || File.Exists(key)) throw new IOException("Key already exists");
                Directory.CreateDirectory(Path.GetDirectoryName(key));
                byte[] blob = ProtectedData.Protect(rsa.ExportCspBlob(true), null, DataProtectionScope.CurrentUser);
                using (var f = File.Open(key, FileMode.CreateNew)) f.Write(blob, 0, blob.Length);
                File.WriteAllText(pub, rsa.ToXmlString(false));
                return;
            }
            rsa.ImportCspBlob(ProtectedData.Unprotect(File.ReadAllBytes(key), null, DataProtectionScope.CurrentUser));
            if (rsa.ToXmlString(false) != File.ReadAllText(pub)) throw new InvalidDataException("Wrong signing key");
            byte[] data = Encoding.ASCII.GetBytes(Console.ReadLine());
            Console.WriteLine(Convert.ToBase64String(rsa.SignData(data, "SHA256")));
        }
    }
}
