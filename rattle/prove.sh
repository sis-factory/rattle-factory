#!/usr/bin/env bash
# Proves and builds the Rattle parts, checks that a deliberate bug is refused, and checks that
# built/permissions is the result. Needs x86-64 Linux with AVX2, 16 GB of memory, git, curl, a C compiler
# and Bazelisk as "bazel".   rattle/prove.sh [--store]   (--store keeps the new program)
set -euo pipefail
cd "$(dirname "$0")"

commit=3237c1496bb7566637d2bacf51c67d8c984d4e56
archive=https://github.com/Abreto/rattle-prebuilt/releases/download/build-3237c1496/rattle-3237c1496-x86_64-linux.tar.gz
archive_sum=5839afeabfed76712ef7ad3cb74ba0469b19f2681ea384dd570c9beedfcd43fc
compiler_sum=f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0
fail() { echo "FAILED: $*" >&2; exit 1; }

[ "$(uname -sm)" = "Linux x86_64" ] || fail "this needs x86-64 Linux"
memory=$(($(awk '/^MemTotal/ {print $2}' /proc/meminfo) / 1024))
[ "$memory" -ge 14500 ] || fail "proving needs 16 GB of memory and there is $memory MB. GitHub proves every change too."

source=.toolchain
if [ "$(git -C "$source" rev-parse HEAD 2>/dev/null)" != "$commit" ] || [ ! -e "$source/.git" ]; then
  mkdir -p "$source"; find "$source" -mindepth 1 -delete; git init -q "$source"
  git -C "$source" fetch -q --depth 1 https://github.com/anthropics/rattle "$commit"
  git -C "$source" checkout -q FETCH_HEAD
fi
[ "$(git -C "$source" rev-parse HEAD)" = "$commit" ] || fail "not the expected source"
if ! echo "$compiler_sum  $source/rattle/build/rattle" | sha256sum -c --status 2>/dev/null; then
  mkdir -p "$source/rattle/build"
  curl -fsSL --retry 3 -o "$source/compiler.tar.gz" "$archive"
  echo "$archive_sum  $source/compiler.tar.gz" | sha256sum -c --quiet
  compiler="$(tar tzf "$source/compiler.tar.gz" | grep -E '(^|/)rattle$')"
  tar xzOf "$source/compiler.tar.gz" "$compiler" > "$source/rattle/build/rattle"
  chmod 755 "$source/rattle/build/rattle"
  echo "$compiler_sum  $source/rattle/build/rattle" | sha256sum -c --quiet
fi

log="$(mktemp)"; trap 'rm -f "$log"' EXIT
build() { bazel build "--local_resources=memory=$((memory * 3 / 4))" //permissions 2>&1 | tee "$log"; }

build || fail "the proofs or the build"
if grep -qi axiom "$log"; then fail "a proof uses an axiom"; fi
result="$(mktemp)"; cp "$(bazel info bazel-bin 2>/dev/null)/permissions/permissions" "$result"

# The same without the check of write access. If this were accepted, the proof would prove nothing.
code=permissions/src/main.rt; cp "$code" "$log.right"
trap 'cp "$log.right" "$code"; rm -f "$log" "$log.right" "$result"' EXIT
grep -v 'if !facts.can_write_repo' "$log.right" > "$code"
[ "$(($(wc -l < "$log.right") - $(wc -l < "$code")))" = 1 ] || fail "the deliberate bug wasn't made"
if build; then fail "a deliberate bug was accepted"; fi
grep -q 'goal returns-clause-code' "$log" || fail "the deliberate bug was refused for another reason"
cp "$log.right" "$code"

if [ "${1:-}" = --store ]; then
  install -m 755 "$result" built/permissions
  { find permissions -type f | LC_ALL=C sort; echo built/permissions; } | xargs sha256sum > built/SHA256SUMS
fi
cmp "$result" built/permissions || fail "built/permissions isn't what these sources give. Run rattle/prove.sh --store"
sha256sum -c --quiet built/SHA256SUMS
echo "ok: proven, built, the deliberate bug is refused, and built/permissions is the result"
