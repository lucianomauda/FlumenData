#!/usr/bin/env bash
# Per-target SOURCE_DATE_EPOCH and revision of the images built by docker-bake.hcl, and the
# build itself (plan task 1.10). The ONE implementation: `just build`, `just up`, `just test`
# and the CI scripts (repro-check.sh, stale-cache-check.sh) all go through it.
#
# What a target's epoch and revision derive from: the last commit that changed one of
#   images/<target>/      conf/<target>/ (when it exists)      docker-bake.hcl
#   and the versions.env keys THE TARGET USES (a commit that changes the value of another
#   key, or only a comment, does not count).
# So a change under images/hive moves hive only, and a docs-only commit moves nothing.
# The keys come from the bake definition, never from a hand-kept list: docker-bake.hcl is
# printed (`docker buildx bake --print`) with every versions.env key set to a unique marker,
# and a key is "used" by a target when its marker shows up anywhere in the target (build
# args, labels, tags). By convention a bake build arg has the name of its versions.env key;
# an arg that is not a versions.env key stops the run. Two couplings follow from the marker
# approach: a variable validation in docker-bake.hcl must accept any non-empty string, and
# labels and tags must use ${KEY} plainly (no function applied to a key, which would hide
# the marker).
#
# History is walked along the FIRST PARENT only (git log --first-parent). On that chain every
# commit after the one found leaves the inputs unchanged against its first parent, so the
# inputs at HEAD equal the inputs at the revision and a revision label identifies one input
# set. A merge that brings in a change (a task branch, a Renovate bump) is itself the commit
# that changed the inputs: after the merge the revision is the merge commit, not the commit on
# the branch. Needs git 2.31 or newer (--diff-merges).
#
# The revision is that commit's hash, with "-dirty" appended when an input has uncommitted
# changes: any change under images/<target>, conf/<target> (untracked and ignored files
# included) or docker-bake.hcl, or a changed VALUE of a key the target uses in versions.env
# (an edited comment is not a change). Outside a git checkout (a tarball) or without a
# commit, the epoch is 1767225600 (2026-01-01T00:00:00Z, fixed so builds from a tarball are
# still reproducible) and the revision is "unknown". Every git call ignores the user's git
# configuration for colours, untracked-file display, signatures, external diff and quoting.
#
# The input scope is enforced, not assumed: the inputs are derived from the target NAME, so
# every default-group target must build from context "." with no named contexts, from
# images/<t>/Dockerfile, with images/<t>/Dockerfile.dockerignore whose first pattern is "*" (deny
# all) and whose "!" re-includes are only under images/<t>/ or conf/<t>/ (no ".."). The
# per-Dockerfile ignore file takes precedence over any root .dockerignore, and it bounds what
# COPY, ADD and bind mounts can read from the context, so no per-instruction source check is
# needed. Every `stack` target must also be in `default` (otherwise it would never get a
# revision and would rebuild forever). A target may only set the bake attributes args, attest,
# context, dockerfile, labels, output, tags (and target, platforms): secret, ssh, network,
# entitlements, cache-from/-to and the like could feed the build from something that is not an
# input of the plan. A violation stops the run.
# Content-reading git calls also ignore git attributes and textconv drivers (--text,
# --no-textconv), so a `versions.env -diff` in a user's attributes cannot hide a change.
#
# Usage:
#   build-plan.sh plan [target|group...]    print "target<TAB>epoch<TAB>revision" (default group)
#   build-plan.sh targets                   print the targets of the default group
#   build-plan.sh keys [target|group...]    print the versions.env keys each target uses
#   build-plan.sh bake [bake args...]       docker buildx bake with the versions.env pins and the
#                                           per-target epoch and revision of every default-group
#                                           target (--no-cache, --metadata-file, --set, targets ...)
#   build-plan.sh ensure [target|group...]  build only the targets whose local image is not
#                                           current: it exists and carries the computed revision
#                                           label, and that revision is a clean commit (40 hex
#                                           characters: not "-dirty", not "unknown"). Works
#                                           offline when nothing has to be built. Default group
#                                           when none is named.
#   build-plan.sh fallback-epoch            print the epoch used without git history
#
# One bake invocation (not one per target) so the targets still build in parallel and a
# single --metadata-file covers them; the per-target values are bake overrides
# (--set <target>.args.SOURCE_DATE_EPOCH=..., --set <target>.labels.<revision label>=...).
# Environment (both or neither; used by stale-cache-check.sh, refused by `ensure`):
# FD_SOURCE_DATE_EPOCH and FD_GIT_REVISION force one epoch and revision on every target
# instead of the computed ones.
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"

FALLBACK_EPOCH=1767225600
REVISION_LABEL=org.opencontainers.image.revision

die() { echo "build-plan: $*" >&2; exit 1; }

# One wrapper for every git call: nothing in the user's git configuration may change what the
# plan sees (colour codes break the greps, showUntrackedFiles=no hides a new input file, a
# signature display pollutes `git log`, an external diff replaces the patch).
g() {
  git -c color.ui=never -c color.diff=never -c color.status=never \
    -c status.showUntrackedFiles=all -c log.showSignature=false -c core.quotePath=true \
    -c diff.external= "$@"
}

# ---- versions.env (parsed, never sourced) --------------------------------------------------
declare -A VAL=()
ORDER=()
while IFS= read -r line; do
  VAL["${line%%=*}"]="${line#*=}"
  ORDER+=("${line%%=*}")
done < <(grep -E '^[A-Z][A-Z0-9_]*=' versions.env)
[ "${#ORDER[@]}" -gt 0 ] || die "no key found in versions.env"

# ---- the bake definition ----------------------------------------------------------------------
# plan_rows <target|group>...: the bake definition printed with every versions.env key set to a
# marker, flattened to tab separated rows "target<TAB>kind<TAB>value". The print is indented
# JSON: "target" at 2 spaces, a target at 4, its attributes at 6, the entries of args/tags
# at 8. Kinds: new (a target), attr (an attribute name), arg (a build arg name), key (a
# marker found), tag, ctx (context), df (dockerfile), contexts / inline (the attribute exists).
plan_rows() {
  local -a sent=()
  local k json err
  for k in "${ORDER[@]}"; do sent+=("$k=FDKEY-$k-FDKEY"); done
  err="$(mktemp)"
  # The two build-context variables only need a value to pass the validation.
  json="$(env "${sent[@]}" SOURCE_DATE_EPOCH=0 GIT_REVISION=plan \
    docker buildx bake -f docker-bake.hcl --print "$@" 2>"$err")" \
    || { cat "$err" >&2; rm -f "$err"; die "docker buildx bake --print failed"; }
  rm -f "$err"
  awk '
    /^  "target": [{]/ { intarget = 1; next }
    intarget && /^  [}]/ { intarget = 0 }
    !intarget { next }
    /^    "[^"]+": [{]$/ { name = $0; sub(/^    "/, "", name); sub(/".*/, "", name); print name "\tnew\t"; next }
    /^      "[^"]+": / { at = $0; sub(/^      "/, "", at); sub(/".*/, "", at); print name "\tattr\t" at }
    /^      "args": [{]/ { inargs = 1; next }
    inargs && /^      [}]/ { inargs = 0 }
    /^      "tags": [[]/ { intags = 1; next }
    intags && /^      []]/ { intags = 0 }
    /^      "context": / { v = $0; sub(/^      "context": "/, "", v); sub(/",?$/, "", v); print name "\tctx\t" v }
    /^      "dockerfile": / { v = $0; sub(/^      "dockerfile": "/, "", v); sub(/",?$/, "", v); print name "\tdf\t" v }
    /^      "contexts": / { print name "\tcontexts\t" }
    /^      "dockerfile-inline": / { print name "\tinline\t" }
    inargs { a = $0; sub(/^ *"/, "", a); sub(/".*/, "", a); print name "\targ\t" a }
    intags { t = $0; sub(/^ *"/, "", t); sub(/",?$/, "", t); print name "\ttag\t" t }
    { s = $0
      while (match(s, /FDKEY-[A-Z0-9_]+-FDKEY/)) {
        print name "\tkey\t" substr(s, RSTART + 6, RLENGTH - 12)
        s = substr(s, RSTART + RLENGTH)
      } }
  ' <<<"$json"
}

# check_scope <target> <context> <dockerfile> <contexts: 0|1> <inline: 0|1>: the input scope of
# one target (see the header).
check_scope() {
  local t="$1" ctx="$2" df="$3" named="$4" inline="$5" f line p first="" n=0
  [ "$ctx" = "." ] || die "target $t: context is '$ctx', must be '.' (its inputs are images/$t and conf/$t)"
  [ "$named" -eq 0 ] || die "target $t: named contexts are not allowed (their content is not an input of the plan)"
  [ "$inline" -eq 0 ] || die "target $t: dockerfile-inline is not allowed"
  [ "$df" = "images/$t/Dockerfile" ] || die "target $t: dockerfile is '$df', must be images/$t/Dockerfile (name = directory)"
  f="images/$t/Dockerfile.dockerignore"
  [ -f "$f" ] || die "target $t: $f is missing (it limits the context to the inputs of the plan)"
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"; line="${line%"${line##*[![:space:]]}"}"
    case "$line" in ''|'#'*) continue ;; esac
    n=$((n + 1))
    if [ "$n" -eq 1 ]; then
      [ "$line" = "*" ] || die "$f: the first pattern must be '*' (deny all), found '$line'"
      first="*"
      continue
    fi
    case "$line" in
      '!'*)
        p="${line#!}"
        case "$p" in *..*) die "$f: '$line' contains '..'" ;; esac
        case "$p" in
          "images/$t/"*|"conf/$t/"*) ;;
          *) die "$f: '$line' re-includes a path outside images/$t/ and conf/$t/" ;;
        esac ;;
    esac
  done <"$f"
  [ -n "$first" ] || die "$f: no pattern; the first pattern must be '*'"
}

# check_definition: every default-group target meets check_scope, and every stack target is in
# the default group. Once per run.
DEFINITION_OK=0
declare -A INDEFAULT=()
check_definition() {
  [ "$DEFINITION_OK" -eq 0 ] || return 0
  local t kind v a
  local -a alist
  local -A ctx=() df=() named=() inline=() instack=() attrs=()
  while IFS=$'\t' read -r t kind v; do
    case "$kind" in
      new) INDEFAULT["$t"]=1; named["$t"]=0; inline["$t"]=0; attrs["$t"]="" ;;
      attr) attrs["$t"]+=" $v" ;;
      ctx) ctx["$t"]="$v" ;;
      df) df["$t"]="$v" ;;
      contexts) named["$t"]=1 ;;
      inline) inline["$t"]=1 ;;
    esac
  done < <(plan_rows default)
  [ "${#INDEFAULT[@]}" -gt 0 ] || die "the default group of docker-bake.hcl is empty"
  for t in "${!INDEFAULT[@]}"; do
    # Allow-list of bake attributes: anything else (secret, ssh, entitlements, network,
    # contexts, dockerfile-inline, cache-from/-to, ...) can feed the build from, or send it to,
    # something that is not an input of the plan.
    read -ra alist <<<"${attrs[$t]}"
    for a in "${alist[@]}"; do
      case "$a" in
        args|attest|context|dockerfile|labels|output|tags|target|platforms) ;;
        *) die "target $t: bake attribute '$a' is not allowed (allowed: args attest context dockerfile labels output tags target platforms)" ;;
      esac
    done
    check_scope "$t" "${ctx[$t]:-}" "${df[$t]:-}" "${named[$t]}" "${inline[$t]}"
  done
  while IFS=$'\t' read -r t kind v; do
    if [ "$kind" = new ]; then instack["$t"]=1; fi
  done < <(plan_rows stack)
  for t in "${!instack[@]}"; do
    [ -n "${INDEFAULT[$t]+x}" ] || die "target $t is in the stack group but not in the default group (it would never get a revision)"
  done
  DEFINITION_OK=1
}

# ---- what each target consumes, from the bake definition -----------------------------------
# After load_targets: TARGETS (names, sorted), TAG[t] (first tag, real values), KEYS[t]
# (space separated versions.env keys, sorted).
declare -A TAG=() KEYS=()
TARGETS=()

load_targets() { # load_targets <target|group>...   (none: the default group)
  local t kind v tag k
  local -a used
  check_definition
  TARGETS=(); TAG=(); KEYS=()
  while IFS=$'\t' read -r t kind v; do
    case "$kind" in
      new)
        [ -n "${INDEFAULT[$t]+x}" ] || die "target $t is not in the default group of docker-bake.hcl"
        TARGETS+=("$t"); KEYS["$t"]="" ;;
      arg)
        [ "$v" = SOURCE_DATE_EPOCH ] && continue
        [ -n "${VAL[$v]+x}" ] || die "target $t: build arg $v is not a versions.env key (bake arg names must equal their key)"
        KEYS["$t"]+=" $v" ;;
      key) KEYS["$t"]+=" $v" ;;
      tag) [ -n "${TAG[$t]:-}" ] || TAG["$t"]="$v" ;;
    esac
  done < <(plan_rows "${@:-default}")
  [ "${#TARGETS[@]}" -gt 0 ] || die "docker-bake.hcl has no target for: ${*:-default}"
  for t in "${TARGETS[@]}"; do
    KEYS["$t"]="$(tr ' ' '\n' <<<"${KEYS[$t]}" | sed '/^$/d' | sort -u | tr '\n' ' ' | sed 's/ $//')"
    tag="${TAG[$t]:-}"
    [ -n "$tag" ] || die "target $t has no tag"
    read -ra used <<<"${KEYS[$t]}"
    for k in "${used[@]}"; do tag="${tag//FDKEY-$k-FDKEY/${VAL[$k]}}"; done
    TAG["$t"]="$tag"
  done
}

# ---- epoch and revision ---------------------------------------------------------------------
have_history() {
  g rev-parse --is-inside-work-tree >/dev/null 2>&1 && g rev-parse --verify -q HEAD >/dev/null 2>&1
}

# --diff-merges needs git 2.31.
require_git() {
  local v major minor
  v="$(git --version | sed -n 's/^git version \([0-9]*\)\.\([0-9]*\).*/\1 \2/p')"
  read -r major minor <<<"$v"
  [ -n "${major:-}" ] || die "cannot read the git version"
  if [ "$major" -lt 2 ] || { [ "$major" -eq 2 ] && [ "$minor" -lt 31 ]; }; then
    die "git $major.$minor is too old: 2.31 or newer is required (git log --diff-merges)"
  fi
}

# The later of two "<committer time> <hash>" values (either may be empty): the descendant
# when one contains the other (the only case on a first-parent chain), else the newer time,
# else the smaller hash.
later_commit() {
  local a="$1" b="$2" ha hb
  [ -n "$a" ] || { printf '%s' "$b"; return 0; }
  [ -n "$b" ] || { printf '%s' "$a"; return 0; }
  ha="${a#* }"; hb="${b#* }"
  if [ "$ha" = "$hb" ]; then printf '%s' "$a"
  elif g merge-base --is-ancestor "$ha" "$hb"; then printf '%s' "$b"
  elif g merge-base --is-ancestor "$hb" "$ha"; then printf '%s' "$a"
  elif [ "${a%% *}" -gt "${b%% *}" ]; then printf '%s' "$a"
  elif [ "${b%% *}" -gt "${a%% *}" ]; then printf '%s' "$b"
  elif [[ "$ha" < "$hb" ]]; then printf '%s' "$a"
  else printf '%s' "$b"
  fi
}

# compute <target>: sets EPOCH and REV.
compute() {
  local t="$1" alt c1 c2 c d
  EPOCH="$FALLBACK_EPOCH"; REV=unknown
  if [ -n "${FD_SOURCE_DATE_EPOCH:-}${FD_GIT_REVISION:-}" ]; then
    [ -n "${FD_SOURCE_DATE_EPOCH:-}" ] && [ -n "${FD_GIT_REVISION:-}" ] \
      || die "FD_SOURCE_DATE_EPOCH and FD_GIT_REVISION go together"
    EPOCH="$FD_SOURCE_DATE_EPOCH"; REV="$FD_GIT_REVISION"
    return 0
  fi
  have_history || return 0
  require_git
  alt="${KEYS[$t]// /|}"
  c1="$(g log -1 --first-parent --no-show-signature --format='%ct %H' -- "images/$t" "conf/$t" docker-bake.hcl)"
  if [ -n "$alt" ]; then
    # --text and --no-textconv: a git attribute (versions.env -diff, a textconv driver) must
    # not change which commits the -G search sees as touching a line.
    c2="$(g log -1 --first-parent --diff-merges=first-parent --no-patch --no-show-signature \
      --text --no-textconv --format='%ct %H' -G"^($alt)=" -- versions.env)"
  else
    c2=""
  fi
  c="$(later_commit "$c1" "$c2")"
  [ -n "$c" ] || return 0
  EPOCH="${c%% *}"; REV="${c#* }"
  # Dirty: the same scope. --ignored keeps ignored files under the image directories counted;
  # --untracked-files=all lists a new file inside a new directory.
  d="$(g status --porcelain --ignored --untracked-files=all -- "images/$t" "conf/$t" docker-bake.hcl)"
  if [ -z "$d" ] && [ -n "$alt" ]; then
    d="$(g diff --text --no-color --no-ext-diff --no-textconv -U0 HEAD -- versions.env | grep -E "^[+-]($alt)=" || true)"
  fi
  # Index flags (git update-index --assume-unchanged / --skip-worktree) hide edits from status
  # and diff, so an input that carries one counts as dirty: `ls-files -v` tags it with a
  # lower-case letter (assume-unchanged) or "S" (skip-worktree).
  if [ -z "$d" ]; then
    d="$(g ls-files -v -- "images/$t" "conf/$t" docker-bake.hcl versions.env | grep -E '^([a-z]|S) ' || true)"
  fi
  if [ -n "$d" ]; then REV="$REV-dirty"; fi
}

cmd_plan() {
  local t
  load_targets "$@"
  for t in "${TARGETS[@]}"; do
    compute "$t"
    printf '%s\t%s\t%s\n' "$t" "$EPOCH" "$REV"
  done
}

# ---- bake -----------------------------------------------------------------------------------
cmd_bake() {
  local -a sets=() pins=()
  local t k plan
  for k in "${ORDER[@]}"; do pins+=("$k=${VAL[$k]}"); done
  load_targets
  plan=""
  for t in "${TARGETS[@]}"; do
    compute "$t"
    sets+=(--set "$t.args.SOURCE_DATE_EPOCH=$EPOCH" --set "$t.labels.$REVISION_LABEL=$REV")
    plan+="  $t: epoch $EPOCH, revision $REV"$'\n'
  done
  printf 'build-plan:\n%s' "$plan" >&2
  # The globals only cover a target outside the default group (lock) and satisfy the
  # validation of docker-bake.hcl; every default-group target is overridden above.
  exec env "${pins[@]}" SOURCE_DATE_EPOCH="$FALLBACK_EPOCH" GIT_REVISION=unknown \
    docker buildx bake -f docker-bake.hcl ${sets[@]+"${sets[@]}"} "$@"
}

# ---- ensure ---------------------------------------------------------------------------------
cmd_ensure() {
  local t have why
  local -a stale=()
  # The forced values exist for the regression test only: they would label an image that the
  # inputs of the checkout do not describe, and `ensure` trusts the label.
  if [ -n "${FD_SOURCE_DATE_EPOCH:-}${FD_GIT_REVISION:-}" ]; then
    die "ensure does not accept FD_SOURCE_DATE_EPOCH or FD_GIT_REVISION (unset them)"
  fi
  load_targets "$@"
  for t in "${TARGETS[@]}"; do
    compute "$t"
    have="$(docker image inspect --format "{{ index .Config.Labels \"$REVISION_LABEL\" }}" "${TAG[$t]}" 2>/dev/null || true)"
    why=""
    # A clean commit id: 40 hex characters (SHA-1) or 64 (SHA-256 repositories).
    if ! [[ "$REV" =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]]; then
      case "$REV" in
        unknown) why="no git revision to compare" ;;
        *-dirty) why="uncommitted changes in its inputs" ;;
        *) why="no clean commit revision" ;;
      esac
    elif [ -z "$have" ]; then why="no local image ${TAG[$t]}"
    elif [ "$have" != "$REV" ]; then why="local image is at ${have:0:12}, inputs at ${REV:0:12}"
    fi
    if [ -n "$why" ]; then
      echo "build-plan: $t: building ($why)" >&2
      stale+=("$t")
    else
      echo "build-plan: $t: up to date (${REV:0:12}), build skipped" >&2
    fi
  done
  if [ "${#stale[@]}" -gt 0 ]; then
    cmd_bake "${stale[@]}"
  fi
}

mode="${1:-}"
[ "$#" -eq 0 ] || shift
case "$mode" in
  plan) cmd_plan "$@" ;;
  targets) load_targets; printf '%s\n' "${TARGETS[@]}" ;;
  keys) load_targets "$@"; for t in "${TARGETS[@]}"; do printf '%s: %s\n' "$t" "${KEYS[$t]}"; done ;;
  bake) cmd_bake "$@" ;;
  ensure) cmd_ensure "$@" ;;
  fallback-epoch) echo "$FALLBACK_EPOCH" ;;
  *) sed -n '/^# Usage:/,/fallback-epoch  /p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
