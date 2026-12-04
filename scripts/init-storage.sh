#!/usr/bin/env bash
# Prepare a Cognibud large-data folder (models, uploads, ChromaDB) on a mounted drive.
#
#   scripts/init-storage.sh /media/$USER/Data/cognibud
#
# Safety: refuses to run unless the target's parent is on a mounted filesystem
# other than the system root, so an unmounted partition can never cause data
# to be written to the system disk. Never formats or modifies partitions.
set -euo pipefail
target="${1:?usage: $0 <dir on the Data partition>}"
target="$(realpath -m "$target")"
parent="$(dirname "$target")"

[[ -d "$parent" ]] || { echo "error: $parent does not exist. Is the Data partition mounted? (open it once in the Files app)"; exit 1; }
mnt="$(findmnt -n -o TARGET -T "$parent")"
fstype="$(findmnt -n -o FSTYPE -T "$parent")"
opts="$(findmnt -n -o OPTIONS -T "$parent")"
if [[ "$mnt" == "/" ]]; then
  echo "error: $parent is on the system root filesystem, not on a separate partition. Mount the Data partition first."
  exit 1
fi
if [[ ",$opts," == *",ro,"* ]]; then
  echo "error: $mnt is mounted read-only (often: Windows Fast Startup/hibernation left NTFS 'dirty'). See docs/setup-laptop.md."
  exit 1
fi

mkdir -p "$target"/{models,uploads,chroma}
if [[ ! -f "$target/.cognibud-storage" ]]; then
  printf 'Cognibud large-data storage. Created %s. Do not delete this marker file.\n' "$(date -Iseconds)" > "$target/.cognibud-storage"
fi
# Write-test (catches permission problems on NTFS mounts).
probe="$target/.write-test-$$"; echo ok > "$probe" && rm -f "$probe"

echo "✓ Cognibud storage ready at $target  (filesystem: $fstype on $mnt)"
df -h "$target" | tail -1 | awk '{print "  free: "$4" of "$2}'
echo
echo "Add this to backend/.env:"
echo "  COGNIBUD_STORAGE_DIR=$target"
