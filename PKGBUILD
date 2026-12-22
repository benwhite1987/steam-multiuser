# Maintainer: Benjamin White <benwhite1987@gmail.com>
pkgname=steam-multiuser
pkgver=2.0.0.dev7
pkgrel=1
pkgdesc="Shared Steam game library manager for multi-user Linux systems"
arch=('any')
url="https://github.com/benwhite1987/steam-multiuser"
license=('GPL-2.0-or-later')
depends=('bash' 'coreutils' 'python>=3.11' 'acl' 'rsync' 'shadow' 'bubblewrap' 'passt')
optdepends=('steam: native Steam client for --launch')
# Development build from this checkout. No dependency on an unpublished tag.
source=('steam-multiuser.sh' 'steam-multiuser.conf.example' 'README.md' 'TESTING.md' 'LICENSE' 'modules.sha256')
sha256sums=('56462edee764b678a3e9079e3acb39a693af2e10940fece3356d15cea0a61d60'
            'b8b847e8884f69fa7bb16e979c2e779049c780a6430e6484d8413d63683a525b'
            '409ddb645364752f569728a2baaa8226d20c05a2ae57f59ee6b99163e864e2e3'
            '5c6b273637df90d4bd100c5eda88f66a4437ca2eb25a61dd70db3b78b5e06f20'
            '5319a96d05a7c279bf68acf58f57b1ece8b3ab2c3dd7af23205f2b8e53da548d'
            '5b78f20c4446cbf7002985978dbf08c1c96fc97fe7baf78e01b49fed592fc614')

prepare() {
    local module
    while read -r _ module; do
        install -Dm644 "$startdir/$module" "$srcdir/$module"
    done < modules.sha256
    sha256sum -c modules.sha256
}

check() {
    bash -n steam-multiuser.sh
    python3 -IB steam_multiuser/cli.py --version
}

package() {
    install -Dm755 steam-multiuser.sh "$pkgdir/usr/bin/steam-multiuser.sh"
    install -Dm644 -t "$pkgdir/usr/lib/steam-multiuser/steam_multiuser" steam_multiuser/*.py

    # Example configuration (installed as .example; user copies to the real path)
    install -Dm644 steam-multiuser.conf.example \
        "$pkgdir/etc/steam-multiuser.conf.example"

    # Documentation
    install -Dm644 README.md "$pkgdir/usr/share/doc/$pkgname/README.md"
    install -Dm644 TESTING.md "$pkgdir/usr/share/doc/$pkgname/TESTING.md"
    install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
