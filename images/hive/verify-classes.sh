#!/bin/sh
# Build-time check of the Hive image (run in the build stage after the jars are
# pruned): every class that conf/hive/metastore-site.xml names in a class-list
# property must exist in a jar of the Hive lib directory. The class names are read
# from the file itself, never repeated here, so a pruned jar or a misspelled class
# fails the build instead of showing up as a ClassNotFoundException at start.
# Usage: verify-classes.sh <metastore-site.xml> <hive lib dir>
set -eu

conf=$1
lib=$2

fail() { echo "BUILD CHECK FAILED: $*" >&2; exit 1; }

# One line per file so a property can be read with a single pattern.
flat=$(tr '\n' ' ' < "$conf")

for key in metastore.catalog.servlet.factory metastore.task.threads.remote compactor.table.optimizers; do
    pattern=$(printf '%s' "$key" | sed 's/\./\\./g')
    value=$(printf '%s' "$flat" |
        sed -n "s|.*<name>${pattern}</name>[[:space:]]*<value>\([^<]*\)</value>.*|\1|p")
    [ -n "$value" ] || fail "$conf does not set $key"
    for class in $(printf '%s' "$value" | tr ',' ' '); do
        entry="$(printf '%s' "$class" | tr '.' '/').class"
        found=0
        for jar in "$lib"/*.jar; do
            # Entry names are stored uncompressed in the jar, so a fixed-string search finds them.
            if grep -q -a -F "$entry" "$jar"; then found=1; break; fi
        done
        [ "$found" -eq 1 ] || fail "$key names $class, which is in no jar of $lib"
        echo "ok: $key -> $class"
    done
done
