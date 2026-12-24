# Catalog signing key

DRSTool can take a newer setting catalog from the latest GitHub release without being updated
itself. It accepts only a package signed with a key listed in `SIGNERS`
(`drstool_core/catalog_package.py`). That list is empty until the steps below are done; until then
releases carry no package and *Catalog update* says that it is not set up.

1. Make a key without a passphrase, outside the repository:

       ssh-keygen -t ed25519 -N "" -C drstool-catalog -f ~/drstool-catalog-key

2. Add the content of `~/drstool-catalog-key` as the Actions secret `CATALOG_SIGNING_KEY`
   (repository › Settings › Secrets and variables › Actions). Keep an offline copy.
3. Put the first two words of `~/drstool-catalog-key.pub` into `SIGNERS`:

       SIGNERS: tuple = ("ssh-ed25519 AAAA...",)

4. The next release builds, signs and checks `drstool-catalog.json`. A key that does not match
   `SIGNERS` stops the release.

Whoever has the private key can change the descriptions, suggested values and recipes that DRSTool
shows. A package cannot contain code or regular expressions.

To change the key, add the new one to `SIGNERS` next to the old one, release, and replace the secret
afterwards. Remove a leaked key from `SIGNERS` and release; versions that still list it keep
accepting it.

`MIN_VERSION` in the same file has to be raised when a catalog file gets a field that older versions
do not know. They then keep the catalog they have.
