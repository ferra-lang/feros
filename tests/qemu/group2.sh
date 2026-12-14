#!/bin/sh
# tests/qemu/group2.sh — Group 2 (Server) backlog gates.
# Subcommands: argon service dhcp slaac pkg ssh acme ab all
# Each scenario builds the Server edition, seeds a disk
# without the setup package (embedded root shell, same
# pattern as phasec/phased), and drives QEMU via
# tests/host/group2-drive.py. Logs in build/group2/.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3 curl ssh sftp ssh-keygen openssl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/group2 build/screenshots

# Packages for gate disks: Server set minus setup (root shell
# on fresh disk) plus Group 2 programs as they land.
PKGS="shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron,dhcp,resolve,v6test,httpsd,sshd,fail2ban,cryptotest,top,burn,service,acme"

build_server() {
    python3 tools/gen-user.py > /dev/null
    ./scripts/build.sh server > build/group2/build.log 2>&1
}

gate_argon() {
    echo "== Group 2 argon: configurable Argon2id parameters =="
    build_server
    printf 'm_kib=12288\nt=3\np=1\n' > build/group2/argon2.conf
    python3 tools/mkferfs.py --packages "$PKGS" \
        --extra /etc/argon2.conf=build/group2/argon2.conf \
        build/group2/argon.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py argon \
        --kernel build/feros.elf --disk build/group2/argon.img \
        --port 18100
}

gate_service() {
    echo "== Group 2 service: service control CLI =="
    build_server
    python3 tools/mkferfs.py --packages "$PKGS" \
        build/group2/service.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py service \
        --kernel build/feros.elf --disk build/group2/service.img \
        --port 18101
}

gate_dhcp() {
    echo "== Group 2 dhcp: renewal daemon =="
    build_server
    python3 tools/mkferfs.py --packages "$PKGS" \
        build/group2/dhcp.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py dhcp \
        --kernel build/feros.elf --disk build/group2/dhcp.img
}

gate_slaac() {
    echo "== Group 2 slaac: global IPv6 + SLAAC =="
    build_server
    python3 tools/mkferfs.py --packages "$PKGS" \
        build/group2/slaac.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py slaac \
        --kernel build/feros.elf --disk build/group2/slaac.img
}

gate_pkg() {
    echo "== Group 2 pkg: signed packages + registry =="
    build_server
    mkdir -p build/group2/pkg
    python3 tools/mkferpkg.py --keygen build/group2/pkg/signing
    python3 - <<'PYEOF'
data = b"BIGPKG-DATA\n" + b"x" * 40000
open("build/group2/pkg/bigdata.txt", "wb").write(data)
open("build/group2/pkg/baddata.txt", "wb").write(b"BADPKG-DATA\n")
open("build/group2/pkg/plaindata.txt", "wb").write(b"PLAINPKG-DATA\n")
open("build/group2/pkg/regdata.txt", "wb").write(b"REGPKG-DATA\n")
PYEOF
    python3 tools/mkferpkg.py --sign build/group2/pkg/signing.key \
        bigpkg 1.0 build/group2/pkg/bigpkg.ferpkg \
        /usr/share/bigpkg/data.txt=build/group2/pkg/bigdata.txt:644:0:0 \
        /bin/bigpkg-hello=build/hello.elf:755:0:0
    python3 tools/mkferpkg.py --sign build/group2/pkg/signing.key \
        badpkg 1.0 build/group2/pkg/badpkg.ferpkg \
        /usr/share/badpkg/data.txt=build/group2/pkg/baddata.txt:644:0:0
    python3 - <<'PYEOF'
p = "build/group2/pkg/badpkg.ferpkg"
data = bytearray(open(p, "rb").read())
i = data.index(b"sig=") + 4
data[i] = ord("0") if data[i] != ord("0") else ord("1")
open(p, "wb").write(data)
PYEOF
    python3 tools/mkferpkg.py plainpkg 1.0 \
        build/group2/pkg/plainpkg.ferpkg \
        /usr/share/plainpkg/data.txt=build/group2/pkg/plaindata.txt:644:0:0
    python3 tools/mkferpkg.py --sign build/group2/pkg/signing.key \
        regpkg 2.0 build/group2/pkg/regpkg.ferpkg \
        /usr/share/regpkg/data.txt=build/group2/pkg/regdata.txt:644:0:0
    HASH=$(python3 tools/mkferpkg.py --hash build/group2/pkg/regpkg.ferpkg)
    printf 'regpkg 2.0 regpkg.ferpkg %s\n' "$HASH" \
        > build/group2/pkg/index.txt
    ls -l build/group2/pkg/bigpkg.ferpkg
    python3 tools/mkferfs.py --packages "$PKGS" \
        --extra /etc/ferra-pkg/trusted.pub=build/group2/pkg/signing.pub \
        --extra /root/bigpkg.ferpkg=build/group2/pkg/bigpkg.ferpkg \
        --extra /root/badpkg.ferpkg=build/group2/pkg/badpkg.ferpkg \
        --extra /root/plainpkg.ferpkg=build/group2/pkg/plainpkg.ferpkg \
        --extra /var/lib/ferra-pkg/registry/index.txt=build/group2/pkg/index.txt \
        --extra /var/lib/ferra-pkg/registry/regpkg.ferpkg=build/group2/pkg/regpkg.ferpkg \
        build/group2/pkg.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py pkg \
        --kernel build/feros.elf --disk build/group2/pkg.img
}

gate_ssh() {
    echo "== Group 2 ssh: PTY, public-key auth, SFTP =="
    build_server
    mkdir -p build/group2/ssh
    rm -f build/group2/ssh/id_ecdsa build/group2/ssh/id_ecdsa.pub \
        build/group2/ssh/bad_ecdsa build/group2/ssh/bad_ecdsa.pub
    ssh-keygen -t ecdsa -b 256 -N '' -C alice@feros \
        -f build/group2/ssh/id_ecdsa > /dev/null
    ssh-keygen -t ecdsa -b 256 -N '' -C mallory@feros \
        -f build/group2/ssh/bad_ecdsa > /dev/null
    python3 tools/mkferfs.py --packages "$PKGS" \
        --extra /home/alice/.ssh/authorized_keys=build/group2/ssh/id_ecdsa.pub:1000:1000:600 \
        build/group2/ssh.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py ssh \
        --kernel build/feros.elf --disk build/group2/ssh.img \
        --port 18102
}

gate_ab() {
    echo "== Group 2 ab: GRUB selects A/B slot from boot.conf, rollback =="
    build_server
    python3 tools/split-kernel.py build/feros.elf build/group2/kb
    extras=""
    i=0
    while [ -f "build/group2/kb$i" ]; do
        extras="$extras --extra /home/kb$i=build/group2/kb$i"
        i=$((i+1))
    done
    python3 tools/mkferfs.py --slots --packages "$PKGS" \
        $extras \
        build/group2/ab.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py ab \
        --kernel build/feros.elf --disk build/group2/ab.img
}

gate_acme() {
    echo "== Group 2 acme: ACME client vs local mock directory =="
    build_server
    mkdir -p build/group2/acme
    cd build/group2/acme
    # Test CA (P-256) + wrong CA + directory server leaf
    # (SAN IP:10.0.2.2, the slirp host gateway the guest uses).
    for n in ca bad-ca server; do
        openssl ecparam -genkey -name prime256v1 -noout \
            -out $n.key 2>/dev/null
    done
    openssl req -new -x509 -key ca.key -out ca.pem -days 3650 \
        -sha256 -subj "/CN=FerOS Test CA" \
        -addext basicConstraints=critical,CA:TRUE \
        -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
    openssl req -new -x509 -key bad-ca.key -out bad-ca.pem \
        -days 3650 -sha256 -subj "/CN=FerOS Test CA" \
        -addext basicConstraints=critical,CA:TRUE \
        -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
    openssl x509 -in ca.pem -outform DER -out ca.der
    openssl x509 -in bad-ca.pem -outform DER -out bad-ca.der
    printf 'subjectAltName=IP:10.0.2.2\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n' > server.ext
    openssl req -new -key server.key -subj "/CN=10.0.2.2" \
        -out server.csr 2>/dev/null
    openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key \
        -CAcreateserial -days 365 -sha256 -extfile server.ext \
        -out server.pem 2>/dev/null
    cat server.pem ca.pem > server-chain.pem
    printf 'directory=https://10.0.2.2:18443/directory\ndomain=example.test\nemail=admin@example.test\nca=/etc/acme/ca.der\nwebroot=/www\ncert=/etc/https/cert.der\ncert_pem=/etc/acme/cert.pem\nkey=/etc/https/key.bin\naccount_key=/etc/acme/account.key\n' > acme.conf
    sed 's|ca=/etc/acme/ca.der|ca=/etc/acme/bad-ca.der|' \
        acme.conf > acme-bad.conf
    cd ../../..
    python3 tools/mkferfs.py --packages "$PKGS" \
        --extra /etc/acme/ca.der=build/group2/acme/ca.der \
        --extra /etc/acme/bad-ca.der=build/group2/acme/bad-ca.der \
        --extra /etc/acme/acme.conf=build/group2/acme/acme.conf \
        --extra /etc/acme/acme-bad.conf=build/group2/acme/acme-bad.conf \
        build/group2/acme.img > build/group2/mkferfs.log
    python3 tests/host/group2-drive.py acme \
        --kernel build/feros.elf --disk build/group2/acme.img \
        --port 18103
}

case "${1:-all}" in
    argon) gate_argon ;;
    service) gate_service ;;
    dhcp) gate_dhcp ;;
    slaac) gate_slaac ;;
    pkg) gate_pkg ;;
    ssh) gate_ssh ;;
    ab) gate_ab ;;
    acme) gate_acme ;;
    all) gate_argon; gate_service; gate_dhcp; gate_slaac; gate_pkg; gate_ssh; gate_ab; gate_acme ;;
    *) echo "usage: $0 [argon|service|dhcp|slaac|pkg|ssh|acme|ab|all]"; exit 2 ;;
esac
echo "Group 2 gate (${1:-all}): PASS"
