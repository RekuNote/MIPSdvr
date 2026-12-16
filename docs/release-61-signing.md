# Release 61 verification key

Release 61 introduces a replacement Ed25519 release key after the original
development machine was lost. The private key is a separate recovery input;
it is never included in Git, the MCT, or a public release asset.

The public key is [update-public-key.pem](../runtime/resources/update-public-key.pem).
Its SHA-256 is:

```
b6d16f6a1a62cf67c453a3f788dc694255152a33eb543c57cdeb0039f1763887
```

New installations made with build 61 use this key. Existing installations
trusting the old key cannot automatically authenticate a build 61 update.
Signature verification is intentionally retained; installing a replacement
key is an explicit owner decision.

To update an existing installation without reinstalling its storage:

1. Obtain the public key from the RekuNote/MIPSdvr release or this repository
   over HTTPS and compare its SHA-256 with the fingerprint above.
2. At the DVR's Debian terminal, install the verified public key:

   ```bash
   sha256sum update-public-key.pem
   sudo install -m 0644 update-public-key.pem /opt/opente3/project/resources/update-public-key.pem
   ```

3. Retry the normal build 61 USB or Wi-Fi software update. Its signed update
   still receives the normal verification and confirmation. Software update
   mode preserves the existing installation's settings and recordings.

This key change alone does not restart the TiVo runtime. Do not install an
unverified key supplied by an untrusted third party.
