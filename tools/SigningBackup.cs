// SPDX-License-Identifier: AGPL-3.0-only
// Maintainer tool only. Never pass a password on the command line or write an unprotected key.
using System;
using System.IO;
using System.Security;
using System.Security.Cryptography;
using System.Runtime.InteropServices;

public static class SigningBackup
{
    static RSACryptoServiceProvider Provider()
    {
        return new RSACryptoServiceProvider(new CspParameters(24) {
            Flags = CspProviderFlags.CreateEphemeralKey
        });
    }

    static char[] Characters(SecureString value)
    {
        var chars = new char[value.Length];
        IntPtr memory = Marshal.SecureStringToGlobalAllocUnicode(value);
        try { Marshal.Copy(memory, chars, 0, chars.Length); }
        finally { Marshal.ZeroFreeGlobalAllocUnicode(memory); }
        return chars;
    }

    static void CheckIdentity(RSA key, string publicPath)
    {
        using var expected = RSA.Create();
        expected.FromXmlString(File.ReadAllText(publicPath));
        byte[] probe = RandomNumberGenerator.GetBytes(32);
        byte[] signature = key.SignData(probe, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
        if (!expected.VerifyData(probe, signature, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1))
            throw new InvalidDataException("Signing identity mismatch");
    }

    static void CheckEncrypted(RSA key, byte[] encrypted, char[] password, string publicPath)
    {
        key.ImportEncryptedPkcs8PrivateKey(password, encrypted, out int count);
        if (count != encrypted.Length) throw new InvalidDataException("Unexpected trailing data");
        CheckIdentity(key, publicPath);
    }

    static void LoadLocal(RSACryptoServiceProvider key, byte[] local, string publicPath)
    {
        byte[] raw = ProtectedData.Unprotect(local, null, DataProtectionScope.CurrentUser);
        try { key.ImportCspBlob(raw); }
        finally { CryptographicOperations.ZeroMemory(raw); }
        CheckIdentity(key, publicPath);
    }

    public static void VerifyLocal(string local, string publicPath)
    {
        using var key = Provider();
        LoadLocal(key, File.ReadAllBytes(local), publicPath);
    }

    static void SaveNew(string path, byte[] content)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        using var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        file.Write(content, 0, content.Length);
        file.Flush(true);
    }

    public static void Backup(string local, string publicPath, string destination,
                              SecureString password, SecureString confirmation)
    {
        if (password.Length < 16) throw new ArgumentException("Password too short");
        char[] chars = Characters(password);
        char[] second = Characters(confirmation);
        try {
            if (!chars.AsSpan().SequenceEqual(second)) throw new ArgumentException("Password mismatch");
            using var key = Provider();
            LoadLocal(key, File.ReadAllBytes(local), publicPath);
            var pbe = new PbeParameters(PbeEncryptionAlgorithm.Aes256Cbc, HashAlgorithmName.SHA256, 600000);
            byte[] encrypted = key.ExportEncryptedPkcs8PrivateKey(chars, pbe);
            SaveNew(destination, encrypted);
            // Read the actual saved file and prove it can sign for the original public key.
            using var check = Provider();
            CheckEncrypted(check, File.ReadAllBytes(destination), second, publicPath);
        } finally {
            Array.Clear(chars, 0, chars.Length);
            Array.Clear(second, 0, second.Length);
        }
    }

    public static void VerifyOrRestore(string backup, string publicPath, SecureString password, string destination)
    {
        if (new FileInfo(backup).Length > 65536) throw new InvalidDataException("Unexpected file size");
        char[] chars = Characters(password);
        try {
            using var key = Provider();
            CheckEncrypted(key, File.ReadAllBytes(backup), chars, publicPath);
            if (String.IsNullOrEmpty(destination)) return;
            byte[] raw = key.ExportCspBlob(true);
            byte[] local;
            try { local = ProtectedData.Protect(raw, null, DataProtectionScope.CurrentUser); }
            finally { CryptographicOperations.ZeroMemory(raw); }
            using var check = Provider();
            LoadLocal(check, local, publicPath);
            SaveNew(destination, local);
        } finally {
            Array.Clear(chars, 0, chars.Length);
        }
    }
}
