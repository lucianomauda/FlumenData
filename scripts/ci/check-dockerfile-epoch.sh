#!/usr/bin/env bash
# Static check of the build-cache rule of the image Dockerfiles (plan task 1.10): the
# build cache must not reuse a file written at an older SOURCE_DATE_EPOCH.
#
# BuildKit keys a RUN on the build args declared above it, so only a RUN below
# `ARG SOURCE_DATE_EPOCH` is rebuilt for a new epoch; a RUN without it (and what it wrote,
# with the times of the build that cached it) is reused. A COPY --from is keyed on the
# CONTENT of its source, not on file times, so it too is reused from an older epoch unless
# a RUN keyed on the epoch comes before it in its stage. So, in every Dockerfile of a bake
# target (images/<target>/Dockerfile):
#   1. every stage that has a RUN declares `ARG SOURCE_DATE_EPOCH` before its first RUN;
#   2. in EVERY stage, no `COPY --from=<a local stage that has a RUN, directly or through
#      the stages it is built FROM or copies from>` comes before the stage's first RUN (a
#      stage without a RUN never has one, so it may not copy from such a stage at all). A
#      `$` reference in a FROM image or a `--from=` is not resolved: it fails closed, as
#      every local stage defined so far whose name it could match;
#   3. `COPY --link --from` is rejected (a linked layer is cached whatever comes before it);
#   4. `RUN --mount=type=cache` is rejected (state that is in no cache key);
#   5. a `# syntax=` directive is rejected (it pulls a frontend image by a floating tag at
#      build time);
#   6. a heredoc that is not terminated before the end of the file is rejected;
#   7. `ADD --checksum` (a download) after a RUN in its stage, or in a stage built from one that
#      has a RUN, is rejected: its cache key includes the RUN before it, which is keyed on the
#      epoch, so a new epoch would download the file again (Maven Central answers HTTP 429 to CI
#      runners that share addresses). A download belongs in a `FROM scratch` stage without a RUN
#      (it is then keyed on its file name and checksum alone);
#   8. the last stage does not `COPY --from` a stage of downloads: COPY keeps the Last-Modified
#      time that the server sent, which differs between a site and its mirror, when it is older
#      than the epoch. It installs them with `install` from a bind mount of that stage;
#   9. an `ADD` of a URL without `--checksum=sha256:` is rejected;
#  10. `MAVEN_REPO` (the build arg that points the jar downloads at a mirror of Maven Central,
#      scripts/ci/lib.sh) appears only on an `ARG MAVEN_REPO=` line and on `ADD --checksum=sha256:`
#      lines, and a stage that declares it has no RUN and is not the last stage. Then the mirror
#      only changes where a checksummed file is fetched from: never a command, an environment
#      variable, a layer of the final image or the cache key of a RUN. (Comments are skipped; a
#      heredoc body is not.)
# Continued lines are joined (also with a `# escape=` directive), comments and heredoc
# bodies are skipped (a heredoc starts only at a word that begins with `<<`). This check is a
# cheap guard that points at the line and cannot see everything (a base image, an ADD of a
# changing URL, a RUN --mount=from): the weekly `scripts/ci/stale-cache-check.sh` builds at
# two epochs and is the final authority.
#
# Usage: scripts/ci/check-dockerfile-epoch.sh [Dockerfile...]
#   (default: images/<target>/Dockerfile of every default-group bake target)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"

files=("$@")
if [ "${#files[@]}" -eq 0 ]; then
  targets_out="$(scripts/ci/build-plan.sh targets)" \
    || { echo "check-dockerfile-epoch: 'build-plan.sh targets' failed" >&2; exit 1; }
  [ -n "$targets_out" ] || { echo "check-dockerfile-epoch: build-plan.sh found no bake target, so there is nothing to check" >&2; exit 1; }
  mapfile -t targets <<<"$targets_out"
  for t in "${targets[@]}"; do files+=("images/$t/Dockerfile"); done
fi
[ -e "${files[0]}" ] || { echo "check-dockerfile-epoch: no Dockerfile found" >&2; exit 1; }

prog="$(cat <<'AWK'
function fail(line, msg) { printf "%s:%d: %s\n", file, line, msg > "/dev/stderr"; bad = 1 }
function trim(s) { sub(/^[ \t]+/, "", s); sub(/[ \t]+$/, "", s); return s }
function ends_esc(s) { s = trim(s); return length(s) > 0 && substr(s, length(s), 1) == esc }
function drop_esc(s) { s = trim(s); return substr(s, 1, length(s) - 1) }
# A name with $VAR or ${VAR} as an anchored regex: literal parts escaped, each reference ".*".
function topattern(s,   out, i, c, n) {
  out = "^"; n = length(s); i = 1
  while (i <= n) {
    c = substr(s, i, 1)
    if (c == "$") {
      i++
      if (substr(s, i, 1) == "{") { while (i <= n && substr(s, i, 1) != "}") i++; i++ }
      else { while (i <= n && substr(s, i, 1) ~ /[A-Za-z0-9_]/) i++ }
      out = out ".*"
      continue
    }
    if (index("\\.[]()*+?{}|^", c) > 0) out = out "\\"
    out = out c
    i++
  }
  return out "$"
}
# The local stages (numbers, space separated) a stage reference can name: the stage itself,
# or, for a reference with $, every stage defined so far whose name matches the pattern.
function resolve(ref,   pat, nm, out) {
  ref = tolower(ref); out = ""
  if (index(ref, "$") > 0) {
    pat = topattern(ref)
    for (nm in names) if (nm ~ pat) out = out " " names[nm]
  } else if (ref in names) out = names[ref]
  else if (ref ~ /^[0-9]+$/) out = ref + 1
  return out
}
# Does stage s hold a file written by a RUN: its own RUN, or through its bases or a COPY --from?
function tainted(s,   r, n, parts, i) {
  if (s in memo) return memo[s]
  memo[s] = 0
  r = has_run[s]
  if (!r) { n = split(bases[s] " " deps[s], parts, " "); for (i = 1; i <= n && !r; i++) r = tainted(parts[i] + 0) }
  memo[s] = r
  return r
}
# Does a base of stage s hold a file written by a RUN?
function base_tainted(s,   n, parts, i) {
  n = split(bases[s], parts, " ")
  for (i = 1; i <= n; i++) if (tainted(parts[i] + 0)) return 1
  return 0
}
# Does stage s hold a file as a server sent it: its own ADD --checksum, or one of its bases? A base
# that is only a variable (FROM ${SPARK_IMAGE}) is an image, not one of the local stages.
function downloads(s,   n, parts, i) {
  if (s in has_dl) return 1
  if (base_ref[s] ~ /^\$(\{[^}]*\}|[A-Za-z0-9_]+)$/) return 0
  n = split(bases[s], parts, " ")
  for (i = 1; i <= n; i++) if (downloads(parts[i] + 0)) return 1
  return 0
}
function instr(text, line,   n, tok, op, i, from, link, img, name, srcs, ns, sl, k, rest, w, strip, bad_src) {
  n = split(text, tok, /[ \t]+/)
  op = toupper(tok[1])
  if (index(text, "MAVEN_REPO") > 0) {
    if (op == "ARG" && tok[2] ~ /^MAVEN_REPO=/) { if (stage > 0) { has_mr[stage] = 1; mr_line[stage] = line } }
    else if (op == "ADD" && text ~ /--checksum=["\047]?sha256:/) { }
    else fail(line, "MAVEN_REPO outside an ARG MAVEN_REPO= line and an ADD --checksum=sha256: line (a mirror must only change where a checksummed file is fetched from)")
  }
  if (op == "FROM") {
    stage++; has_arg = 0; keyed = 0; seen_run = 0; has_run[stage] = 0; deps[stage] = ""; bases[stage] = ""
    i = 2
    while (i <= n && tok[i] ~ /^--/) i++
    img = tok[i]; name = ""
    if (toupper(tok[i + 1]) == "AS") name = tolower(tok[i + 2])
    bases[stage] = resolve(img); base_ref[stage] = img
    if (name != "") names[name] = stage
  } else if (op == "ARG") {
    if (tok[2] ~ /^SOURCE_DATE_EPOCH(=|$)/) has_arg = 1
  } else if (op == "RUN") {
    if (stage > 0) {
      for (i = 2; i <= n && tok[i] ~ /^--/; i++)
        if (tok[i] ~ /^--mount=/ && tok[i] ~ /type=cache/) fail(line, "RUN --mount=type=cache is not allowed (state that is in no cache key)")
      if (!has_arg) fail(line, "RUN in stage " stage " without ARG SOURCE_DATE_EPOCH above it (a cached layer would keep the file times of an older epoch)")
      has_run[stage] = 1; seen_run = 1
      if (has_arg) keyed = 1
    }
  } else if (op == "COPY" || op == "ADD") {
    from = ""; link = 0; sum = 0
    for (i = 2; i <= n && tok[i] ~ /^--/; i++) {
      if (tok[i] ~ /^--checksum=["\047]?sha256:/) sum = 1
      if (tok[i] ~ /^--from=/) from = substr(tok[i], 8)
      if (tok[i] ~ /^--link$/ || tok[i] ~ /^--link=true$/) link = 1
    }
    if (op == "ADD" && sum && stage > 0) {
      has_dl[stage] = 1
      if (seen_run || base_tainted(stage))
        fail(line, "ADD --checksum after a RUN in stage " stage " (its own or of its base): its cache key includes that RUN, so a new epoch downloads the file again; fetch it in a FROM scratch stage without a RUN and install it from a bind mount of that stage")
    }
    # A source that starts with $ is not resolved: it fails closed.
    if (op == "ADD" && !sum)
      for (; i < n; i++) if (tok[i] ~ /^["\047]?(\$|[A-Za-z]+:\/\/|git@)/) { fail(line, "ADD of a URL without --checksum=sha256:"); break }
    if (from != "" && stage > 0) {
      if (link) fail(line, op " --link --from is not allowed (a linked layer is cached whatever precedes it)")
      srcs = resolve(from)
      ns = split(srcs, sl, " ")
      bad_src = 0
      for (k = 1; k <= ns; k++) {
        if (sl[k] + 0 > 0 && sl[k] + 0 < stage) {
          deps[stage] = deps[stage] " " sl[k]
          if (!keyed && tainted(sl[k] + 0)) bad_src = 1
          if (downloads(sl[k] + 0)) { dl_stage = stage; dl_line = line; dl_from = from }
        }
      }
      if (bad_src) fail(line, "COPY --from=" from " before the first RUN keyed on SOURCE_DATE_EPOCH of stage " stage " (it would come from the cache with the file times of an older epoch" (index(from, "$") > 0 ? "; a $ reference is checked against every local stage it could match" : "") ")")
    }
  }
  if (op == "RUN" || op == "COPY" || op == "ADD") {
    rest = text; nh = 0
    while (match(rest, /(^|[ \t])<<-?[ \t]*["\047]?[A-Za-z_][A-Za-z0-9_]*["\047]?/)) {
      w = substr(rest, RSTART, RLENGTH)
      sub(/^[ \t]+/, "", w)
      strip = (w ~ /^<<-/)
      sub(/^<<-?[ \t]*["\047]?/, "", w); sub(/["\047]$/, "", w)
      nh++; hw[nh] = w; hs[nh] = strip
      rest = substr(rest, RSTART + RLENGTH)
    }
    if (nh > 0) { inhd = 1; hi = 1; hd_line = line }
  }
}
BEGIN { esc = "\\" }
{
  line = $0; sub(/\r$/, "", line)
  if (inhd) {
    if (index(line, "MAVEN_REPO") > 0) fail(NR, "MAVEN_REPO in a heredoc body (a mirror must only change where a checksummed file is fetched from)")
    t = line
    if (hs[hi]) sub(/^\t+/, "", t)
    if (t == hw[hi]) { hi++; if (hi > nh) inhd = 0 }
    next
  }
  if (incont) {
    if (line ~ /^[ \t]*#/ || line ~ /^[ \t]*$/) next
    if (ends_esc(line)) { cur = cur " " drop_esc(line); next }
    cur = cur " " trim(line); incont = 0
    instr(trim(cur), startline)
    next
  }
  if (line ~ /^[ \t]*$/) next
  if (line ~ /^[ \t]*#/) {
    if (!seen && line ~ /^#[ \t]*escape[ \t]*=/) { v = line; sub(/^#[ \t]*escape[ \t]*=[ \t]*/, "", v); esc = substr(v, 1, 1) }
    if (!seen && line ~ /^#[ \t]*syntax[ \t]*=/) fail(NR, "a # syntax= directive is not allowed (it pulls a frontend image by a floating tag at build time)")
    next
  }
  seen = 1
  if (ends_esc(line)) { cur = drop_esc(line); incont = 1; startline = NR; next }
  instr(trim(line), NR)
}
END {
  if (stage == 0) fail(NR, "no FROM instruction")
  if (dl_stage == stage && stage > 0)
    fail(dl_line, "COPY --from=" dl_from " in the last stage takes a download with the time that its server sent; install it from a bind mount of that stage (RUN --mount=type=bind,from=...)")
  for (s in has_mr) {
    if (has_run[s]) fail(mr_line[s], "ARG MAVEN_REPO in stage " s ", which has a RUN: the mirror would reach a RUN environment and its cache key; declare it in a FROM scratch stage with ADD --checksum only")
    if (s + 0 == stage) fail(mr_line[s], "ARG MAVEN_REPO in the last stage: the mirror would reach the image history; declare it in a FROM scratch stage with ADD --checksum only")
  }
  if (inhd) fail(hd_line, "heredoc is not terminated before the end of the file")
  exit bad
}
AWK
)"

rc=0
for f in "${files[@]}"; do
  awk -v file="$f" "$prog" "$f" || rc=1
done

if [ "$rc" -ne 0 ]; then
  echo "check-dockerfile-epoch: the Dockerfile cache rule is violated (the rule is written at the top of this script)" >&2
  exit 1
fi
echo "check-dockerfile-epoch: ok (${#files[@]} Dockerfiles)"
