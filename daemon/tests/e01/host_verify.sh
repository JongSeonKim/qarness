# E01 arch-epic-daemon-connection-readiness.md, "첫 실행 전 외부 검증" from qarness planning repo a57da4e (formerly vault 55bfc06).
set -eu
OPENSSL=${OPENSSL:-openssl}
openssl_version=$("$OPENSSL" version) || openssl_version=
case "$openssl_version" in
  "OpenSSL 3."*) ;;
  *)
    printf '%s\n' 'OpenSSL 3을 확인할 수 없습니다. OpenSSL 3을 설치하고 검증에 사용할 실행 파일의 경로와 버전을 다시 확인하세요.' >&2
    exit 1
    ;;
esac
"$OPENSSL" pkey -pubin -in trusted.pem -outform DER -out trusted.der
test "$("$OPENSSL" dgst -sha256 -r trusted.der | cut -d ' ' -f 1)" = "$TRUSTED_SPKI_SHA256"
test "$(jq -er '.key_id' release.sig)" = "$TRUSTED_KEY_ID"
sig=$(jq -er '.signature | select(test("^[A-Za-z0-9_-]{86}$"))' release.sig)
printf '%s==' "$sig" | tr '_-' '/+' | "$OPENSSL" base64 -d -A -out release.sig.bin
"$OPENSSL" pkeyutl -verify -pubin -inkey trusted.pem -rawin -in release.json -sigfile release.sig.bin
test "$("$OPENSSL" dgst -sha256 -r release.json | cut -d ' ' -f 1)" = "$APPROVED_MANIFEST_SHA256"
