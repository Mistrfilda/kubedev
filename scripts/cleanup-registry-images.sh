#!/usr/bin/env bash

set -euo pipefail

REGISTRY_URL="${REGISTRY_URL:-http://192.168.1.245:32000}"
KEEP_COUNT=5
APPLY=false
RUN_GARBAGE_COLLECTION=false
SKIP_KUBERNETES_CHECK=false
VERBOSE=false

REPOSITORIES=(
    "my-portfolio-tracker-nginx"
    "my-portfolio-tracker-php"
)

MANIFEST_ACCEPT="application/vnd.docker.distribution.manifest.v2+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json"
KUBECTL_COMMAND=()
KUBERNETES_AVAILABLE=false
WORK_DIR=""

REGISTRY_READ_ONLY_CHANGED=false
REGISTRY_READ_ONLY_WAS_PRESENT=false
REGISTRY_READ_ONLY_ORIGINAL_VALUE=""

usage() {
    printf '%s\n' \
        "Usage: $0 [options]" \
        "" \
        "Deletes old numeric tags from the two my-portfolio-tracker repositories." \
        "The default mode is a read-only preview." \
        "" \
        "Options:" \
        "  --keep NUMBER              Keep the newest NUMBER numeric tags (default: 5)." \
        "  --registry-url URL         Registry base URL (default: ${REGISTRY_URL})." \
        "  --apply                    Delete the manifests selected by the preview." \
        "  --garbage-collect          After deletion, safely run registry garbage collection." \
        "                             Requires --apply and working Kubernetes access." \
        "  --skip-kubernetes-check    Allow --apply without protecting images used by Kubernetes." \
        "  --verbose                  Print every tag and manifest digest selected for deletion." \
        "  -h, --help                 Show this help." \
        "" \
        "Examples:" \
        "  $0" \
        "  $0 --apply" \
        "  $0 --apply --garbage-collect"
}

log() {
    printf '%s\n' "$*"
}

warn() {
    printf 'WARNING: %s\n' "$*" >&2
}

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"
}

line_count() {
    awk 'END { print NR + 0 }' "$1"
}

join_file() {
    awk '
        BEGIN { first = 1 }
        {
            printf "%s%s", first ? "" : ", ", $0
            first = 0
        }
        END { print "" }
    ' "$1"
}

cleanup_work_dir() {
    if [[ -z "${WORK_DIR:-}" ]]; then
        return
    fi

    case "$WORK_DIR" in
        */kubedev-registry-cleanup.*)
            rm -rf -- "$WORK_DIR"
            ;;
        *)
            warn "Refusing to remove unexpected temporary directory: $WORK_DIR"
            ;;
    esac
}

restore_registry_write_mode() {
    if [[ "$REGISTRY_READ_ONLY_CHANGED" != true ]]; then
        return
    fi

    warn "Restoring the registry write mode."

    if [[ "$REGISTRY_READ_ONLY_WAS_PRESENT" == true ]]; then
        if ! "${KUBECTL_COMMAND[@]}" -n container-registry set env deployment/registry \
            "REGISTRY_STORAGE_MAINTENANCE=${REGISTRY_READ_ONLY_ORIGINAL_VALUE}" >/dev/null; then
            return 1
        fi
    else
        if ! "${KUBECTL_COMMAND[@]}" -n container-registry set env deployment/registry \
            REGISTRY_STORAGE_MAINTENANCE- >/dev/null; then
            return 1
        fi
    fi

    if ! "${KUBECTL_COMMAND[@]}" -n container-registry rollout status deployment/registry \
        --timeout=180s >/dev/null; then
        return 1
    fi

    REGISTRY_READ_ONLY_CHANGED=false
}

on_exit() {
    local exit_code=$?
    trap - EXIT

    if [[ "$REGISTRY_READ_ONLY_CHANGED" == true ]]; then
        if ! restore_registry_write_mode; then
            warn "Automatic restoration of registry write mode failed. Check the registry deployment."
            exit_code=1
        fi
    fi

    cleanup_work_dir
    exit "$exit_code"
}

trap on_exit EXIT

while [[ $# -gt 0 ]]; do
    case "$1" in
        --keep)
            [[ $# -ge 2 ]] || die "--keep requires a value"
            KEEP_COUNT="$2"
            shift 2
            ;;
        --registry-url)
            [[ $# -ge 2 ]] || die "--registry-url requires a value"
            REGISTRY_URL="$2"
            shift 2
            ;;
        --apply)
            APPLY=true
            shift
            ;;
        --garbage-collect)
            RUN_GARBAGE_COLLECTION=true
            shift
            ;;
        --skip-kubernetes-check)
            SKIP_KUBERNETES_CHECK=true
            shift
            ;;
        --verbose)
            VERBOSE=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "Unknown option: $1"
            ;;
    esac
done

[[ "$KEEP_COUNT" =~ ^[1-9][0-9]*$ ]] || die "--keep must be a positive integer"

REGISTRY_URL="${REGISTRY_URL%/}"
case "$REGISTRY_URL" in
    http://*|https://*)
        ;;
    *)
        die "Registry URL must start with http:// or https://"
        ;;
esac

if [[ "$RUN_GARBAGE_COLLECTION" == true && "$APPLY" != true ]]; then
    die "--garbage-collect requires --apply"
fi

require_command curl
require_command jq
require_command awk
require_command sort
require_command mktemp

CURL=(
    curl
    --silent
    --show-error
    --connect-timeout 5
    --max-time 30
)

TEMP_BASE="${TMPDIR:-/tmp}"
WORK_DIR="$(mktemp -d "${TEMP_BASE%/}/kubedev-registry-cleanup.XXXXXX")"

detect_kubernetes() {
    if command -v kubectl >/dev/null 2>&1; then
        KUBECTL_COMMAND=(kubectl)
        if "${KUBECTL_COMMAND[@]}" get --raw='/readyz' >/dev/null 2>&1; then
            return 0
        fi
    fi

    if command -v microk8s >/dev/null 2>&1; then
        KUBECTL_COMMAND=(microk8s kubectl)
        if "${KUBECTL_COMMAND[@]}" get --raw='/readyz' >/dev/null 2>&1; then
            return 0
        fi
    fi

    if [[ -x /snap/bin/microk8s ]]; then
        KUBECTL_COMMAND=(/snap/bin/microk8s kubectl)
        if "${KUBECTL_COMMAND[@]}" get --raw='/readyz' >/dev/null 2>&1; then
            return 0
        fi
    fi

    KUBECTL_COMMAND=()
    return 1
}

collect_protected_kubernetes_tags() {
    local images=""
    local output
    local image
    local repository
    local tag
    local protected_file="$WORK_DIR/protected-tags.tsv"

    : > "$protected_file"

    if ! output="$("${KUBECTL_COMMAND[@]}" get deployment,statefulset,daemonset -A \
        -o 'jsonpath={range .items[*]}{range .spec.template.spec.initContainers[*]}{.image}{"\n"}{end}{range .spec.template.spec.containers[*]}{.image}{"\n"}{end}{end}')"; then
        return 1
    fi
    images+="${output}"$'\n'

    if ! output="$("${KUBECTL_COMMAND[@]}" get cronjob -A \
        -o 'jsonpath={range .items[*]}{range .spec.jobTemplate.spec.template.spec.initContainers[*]}{.image}{"\n"}{end}{range .spec.jobTemplate.spec.template.spec.containers[*]}{.image}{"\n"}{end}{end}')"; then
        return 1
    fi
    images+="${output}"$'\n'

    if ! output="$("${KUBECTL_COMMAND[@]}" get pod -A \
        --field-selector='status.phase!=Succeeded,status.phase!=Failed' \
        -o 'jsonpath={range .items[*]}{range .spec.initContainers[*]}{.image}{"\n"}{end}{range .spec.containers[*]}{.image}{"\n"}{end}{end}')"; then
        return 1
    fi
    images+="${output}"$'\n'

    while IFS= read -r image; do
        [[ -n "$image" ]] || continue

        for repository in "${REPOSITORIES[@]}"; do
            case "$image" in
                */"${repository}":*|"${repository}":*)
                    tag="${image##*:}"
                    tag="${tag%%@*}"

                    if [[ "$tag" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]]; then
                        printf '%s\t%s\n' "$repository" "$tag" >> "$protected_file"
                    fi
                    ;;
            esac
        done
    done <<< "$images"

    sort -u -o "$protected_file" "$protected_file"
}

manifest_digest() {
    local repository="$1"
    local tag="$2"
    local headers
    local digest

    if ! headers="$("${CURL[@]}" --fail --head \
        --header "Accept: ${MANIFEST_ACCEPT}" \
        "${REGISTRY_URL}/v2/${repository}/manifests/${tag}")"; then
        return 1
    fi

    digest="$(
        printf '%s\n' "$headers" |
            awk -F ':' '
                tolower($1) == "docker-content-digest" {
                    sub(/^[^:]*:[[:space:]]*/, "")
                    gsub(/\r/, "")
                    print
                    exit
                }
            '
    )"

    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
    printf '%s\n' "$digest"
}

if detect_kubernetes; then
    KUBERNETES_AVAILABLE=true
    log "Kubernetes connection: ${KUBECTL_COMMAND[*]}"

    if ! collect_protected_kubernetes_tags; then
        if [[ "$APPLY" == true && "$SKIP_KUBERNETES_CHECK" != true ]]; then
            die "Failed to collect image tags used by Kubernetes"
        fi
        warn "Failed to collect image tags used by Kubernetes."
    fi
else
    : > "$WORK_DIR/protected-tags.tsv"

    if [[ "$APPLY" == true && "$SKIP_KUBERNETES_CHECK" != true ]]; then
        die "Kubernetes is unavailable. Refusing --apply without --skip-kubernetes-check"
    fi

    warn "Kubernetes is unavailable; running without live workload protection."
fi

if [[ "$RUN_GARBAGE_COLLECTION" == true && "$KUBERNETES_AVAILABLE" != true ]]; then
    die "Garbage collection requires working Kubernetes access"
fi

"${CURL[@]}" --fail "${REGISTRY_URL}/v2/" >/dev/null ||
    die "Registry is not reachable at ${REGISTRY_URL}"

log "Registry: $REGISTRY_URL"
log "Retention: newest $KEEP_COUNT numeric tags per repository"
if [[ "$APPLY" == true ]]; then
    log "Mode: APPLY"
else
    log "Mode: DRY RUN (nothing will be deleted)"
fi
log ""

TOTAL_DELETE_TAGS=0
TOTAL_DELETE_DIGESTS=0

build_repository_plan() {
    local repository="$1"
    local tags_json="$WORK_DIR/${repository}.tags.json"
    local all_tags="$WORK_DIR/${repository}.all-tags"
    local numeric_tags="$WORK_DIR/${repository}.numeric-tags"
    local keep_tags="$WORK_DIR/${repository}.keep-tags"
    local delete_candidates="$WORK_DIR/${repository}.delete-candidates"
    local inventory="$WORK_DIR/${repository}.inventory.tsv"
    local keep_digests="$WORK_DIR/${repository}.keep-digests"
    local delete_rows="$WORK_DIR/${repository}.delete-rows.tsv"
    local skipped_rows="$WORK_DIR/${repository}.skipped-rows.tsv"
    local delete_digests="$WORK_DIR/${repository}.delete-digests"
    local tag
    local digest
    local tag_count
    local delete_tag_count
    local delete_digest_count
    local oldest_delete=""
    local newest_delete=""

    "${CURL[@]}" --fail --output "$tags_json" \
        "${REGISTRY_URL}/v2/${repository}/tags/list" ||
        die "Failed to list tags for ${repository}"

    jq -e '.tags == null or (.tags | type == "array")' "$tags_json" >/dev/null ||
        die "Unexpected tag response for ${repository}"

    jq -r '(.tags // [])[]' "$tags_json" > "$all_tags"

    while IFS= read -r tag; do
        [[ -n "$tag" ]] || continue
        [[ ${#tag} -le 128 ]] || die "Unexpected tag in ${repository}: $tag"
        [[ "$tag" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]] ||
            die "Unexpected tag in ${repository}: $tag"
    done < "$all_tags"

    jq -r '
        [(.tags // [])[] | select(test("^[0-9]+([.][0-9]+)*$"))]
        | sort_by(split(".") | map(tonumber))
        | .[]
    ' "$tags_json" > "$numeric_tags"

    jq -r --argjson keep "$KEEP_COUNT" '
        [(.tags // [])[] | select(test("^[0-9]+([.][0-9]+)*$"))]
        | sort_by(split(".") | map(tonumber))
        | .[-$keep:][]
    ' "$tags_json" > "$keep_tags"

    jq -r '
        (.tags // [])[]
        | select(test("^[0-9]+([.][0-9]+)*$") | not)
    ' "$tags_json" >> "$keep_tags"

    awk -F '\t' -v repository="$repository" '
        $1 == repository { print $2 }
    ' "$WORK_DIR/protected-tags.tsv" >> "$keep_tags"

    sort -u -o "$keep_tags" "$keep_tags"

    awk '
        FILENAME == ARGV[1] {
            keep[$0] = 1
            next
        }
        !($0 in keep)
    ' "$keep_tags" "$numeric_tags" > "$delete_candidates"

    tag_count="$(line_count "$all_tags")"

    log "${repository}: resolving ${tag_count} manifest digests..."
    : > "$inventory"

    while IFS= read -r tag; do
        [[ -n "$tag" ]] || continue

        if ! digest="$(manifest_digest "$repository" "$tag")"; then
            die "Failed to resolve manifest digest for ${repository}:${tag}"
        fi

        printf '%s\t%s\n' "$tag" "$digest" >> "$inventory"
    done < "$all_tags"

    awk -F '\t' '
        FILENAME == ARGV[1] {
            keep[$1] = 1
            next
        }
        $1 in keep { print $2 }
    ' "$keep_tags" "$inventory" |
        sort -u > "$keep_digests"

    awk -F '\t' '
        FILENAME == ARGV[1] {
            keep_digest[$1] = 1
            next
        }
        FILENAME == ARGV[2] {
            candidate[$1] = 1
            next
        }
        ($1 in candidate) && !($2 in keep_digest) {
            print $1 "\t" $2
        }
    ' "$keep_digests" "$delete_candidates" "$inventory" > "$delete_rows"

    awk -F '\t' '
        FILENAME == ARGV[1] {
            keep_digest[$1] = 1
            next
        }
        FILENAME == ARGV[2] {
            candidate[$1] = 1
            next
        }
        ($1 in candidate) && ($2 in keep_digest) {
            print $1 "\t" $2
        }
    ' "$keep_digests" "$delete_candidates" "$inventory" > "$skipped_rows"

    awk -F '\t' '!seen[$2]++ { print $2 }' "$delete_rows" > "$delete_digests"

    delete_tag_count="$(line_count "$delete_rows")"
    delete_digest_count="$(line_count "$delete_digests")"

    if [[ -s "$delete_candidates" ]]; then
        oldest_delete="$(awk 'NR == 1 { print; exit }' "$delete_candidates")"
        newest_delete="$(awk 'END { print }' "$delete_candidates")"
    fi

    log "  Keep tags: $(join_file "$keep_tags")"
    log "  Delete: ${delete_tag_count} tags / ${delete_digest_count} unique manifests"

    if [[ -n "$oldest_delete" ]]; then
        log "  Candidate range: ${oldest_delete} ... ${newest_delete}"
    fi

    if [[ -s "$skipped_rows" ]]; then
        warn "${repository}: some old tags share a manifest with a kept tag and will not be deleted."
        if [[ "$VERBOSE" == true ]]; then
            awk -F '\t' '{ print "  SKIP " $1 " -> " $2 }' "$skipped_rows"
        fi
    fi

    if [[ "$VERBOSE" == true ]]; then
        awk -F '\t' '{ print "  DELETE " $1 " -> " $2 }' "$delete_rows"
    fi

    TOTAL_DELETE_TAGS=$((TOTAL_DELETE_TAGS + delete_tag_count))
    TOTAL_DELETE_DIGESTS=$((TOTAL_DELETE_DIGESTS + delete_digest_count))
    log ""
}

for repository in "${REPOSITORIES[@]}"; do
    build_repository_plan "$repository"
done

log "Total selected: ${TOTAL_DELETE_TAGS} tags / ${TOTAL_DELETE_DIGESTS} unique manifests"

if [[ "$APPLY" != true ]]; then
    log "Dry run complete. Re-run with --apply to delete these manifests."
    exit 0
fi

delete_repository_manifests() {
    local repository="$1"
    local delete_digests="$WORK_DIR/${repository}.delete-digests"
    local digest
    local http_code

    while IFS= read -r digest; do
        [[ -n "$digest" ]] || continue

        if ! http_code="$("${CURL[@]}" --output /dev/null --write-out '%{http_code}' \
            --request DELETE \
            "${REGISTRY_URL}/v2/${repository}/manifests/${digest}")"; then
            die "Delete request failed for ${repository}@${digest}"
        fi

        case "$http_code" in
            202)
                log "Deleted ${repository}@${digest}"
                ;;
            404)
                warn "Manifest already absent: ${repository}@${digest}"
                ;;
            *)
                die "Registry returned HTTP ${http_code} for ${repository}@${digest}"
                ;;
        esac
    done < "$delete_digests"
}

set_registry_read_only() {
    local env_name
    local maintenance

    env_name="$("${KUBECTL_COMMAND[@]}" -n container-registry get deployment registry \
        -o 'jsonpath={range .spec.template.spec.containers[0].env[?(@.name=="REGISTRY_STORAGE_MAINTENANCE")]}{.name}{end}')"

    REGISTRY_READ_ONLY_ORIGINAL_VALUE="$("${KUBECTL_COMMAND[@]}" -n container-registry get deployment registry \
        -o 'jsonpath={range .spec.template.spec.containers[0].env[?(@.name=="REGISTRY_STORAGE_MAINTENANCE")]}{.value}{end}')"

    if [[ -n "$env_name" ]]; then
        REGISTRY_READ_ONLY_WAS_PRESENT=true
    fi

    maintenance="$REGISTRY_READ_ONLY_ORIGINAL_VALUE"
    [[ -n "$maintenance" ]] || maintenance='{}'
    if ! maintenance="$(printf '%s' "$maintenance" | jq -ce '
        if type != "object" then error("maintenance must be an object")
        else .readonly = ((.readonly // {}) + {enabled: true}) end
    ')"; then
        die "Existing REGISTRY_STORAGE_MAINTENANCE must be a JSON object for automatic GC"
    fi

    if [[ "$REGISTRY_READ_ONLY_WAS_PRESENT" == true ]] &&
        printf '%s' "$REGISTRY_READ_ONLY_ORIGINAL_VALUE" | jq -e '.readonly.enabled == true' >/dev/null; then
        log "Registry was already read-only."
        return
    fi

    # Distribution 2.x misdecodes the deeply nested ...READONLY_ENABLED override.
    # Passing the whole maintenance mapping avoids its startup panic.
    "${KUBECTL_COMMAND[@]}" -n container-registry set env deployment/registry \
        "REGISTRY_STORAGE_MAINTENANCE=${maintenance}" >/dev/null
    REGISTRY_READ_ONLY_CHANGED=true

    "${KUBECTL_COMMAND[@]}" -n container-registry rollout status deployment/registry \
        --timeout=180s >/dev/null
}

ready_registry_pod() {
    local selector
    local pods
    local attempt
    local exec_log="$WORK_DIR/registry-exec-probe.log"

    selector="$("${KUBECTL_COMMAND[@]}" -n container-registry get deployment registry \
        -o 'go-template={{range $key, $value := .spec.selector.matchLabels}}{{$key}}={{$value}},{{end}}')"
    selector="${selector%,}"
    [[ -n "$selector" ]] || die "Registry deployment has no pod selector"

    # Pod readiness and the kubelet's exec connection can lag rollout completion.
    for attempt in {1..15}; do
        pods="$("${KUBECTL_COMMAND[@]}" -n container-registry get pods -l "$selector" \
            -o 'jsonpath={range .items[*]}{.metadata.name}{"\t"}{.metadata.deletionTimestamp}{"\t"}{.status.containerStatuses[0].ready}{"\n"}{end}' |
            awk -F '\t' '$2 == "" && $3 == "true" { print $1 }')"

        if [[ -n "$pods" && "$pods" != *$'\n'* ]]; then
            if "${KUBECTL_COMMAND[@]}" -n container-registry exec "$pods" -- \
                registry --version > "$exec_log" 2>&1; then
                printf '%s\n' "$pods"
                return
            fi
        fi
        sleep 2
    done
    [[ ! -f "$exec_log" ]] || cat "$exec_log" >&2
    die "Registry did not provide exactly one ready pod with a working exec connection"
}

registry_gc_config() {
    local v2=/etc/docker/registry/config.yml
    local v3=/etc/distribution/config.yml
    local config

    # Inspect file metadata only. Never guess a path or retry a failed GC.
    config="$("${KUBECTL_COMMAND[@]}" -n container-registry exec "$1" -- sh -ec '
        for path do
            [ -e "$path" ] || continue
            [ -f "$path" ] && [ -r "$path" ] && [ -s "$path" ] || exit 1
            printf "%s\n" "$path"
        done
    ' sh "$v2" "$v3")" || die "Cannot verify the registry configuration"
    [[ "$config" == "$v2" || "$config" == "$v3" ]] ||
        die "Expected exactly one standard Distribution 2 or 3 configuration"
    printf '%s\n' "$config"
}

run_registry_garbage_collection() {
    local registry_pod
    local config
    local gc_log="$WORK_DIR/registry-garbage-collection.log"
    local write_status

    log "Switching registry to read-only mode..."
    set_registry_read_only

    # exec deployment/registry can select the old pod while it is terminating.
    registry_pod="$(ready_registry_pod)"
    config="$(registry_gc_config "$registry_pod")"
    [[ "$config" == "$1" ]] || die "Registry configuration path changed during the rollout"
    # Verify the API refuses writes before deleting any blobs.
    write_status="$("${CURL[@]}" --output /dev/null --write-out '%{http_code}' \
        --request POST "${REGISTRY_URL}/v2/${REPOSITORIES[0]}/blobs/uploads/")"
    [[ "$write_status" == 405 ]] ||
        die "Registry did not reject an upload in read-only mode (HTTP ${write_status})"
    log "Running registry garbage collection in ${registry_pod}..."
    if ! "${KUBECTL_COMMAND[@]}" -n container-registry exec "$registry_pod" -- \
        registry garbage-collect "$config" > "$gc_log" 2>&1; then
        cat "$gc_log" >&2
        die "Registry garbage collection failed"
    fi
    awk '/^[0-9]+ blobs marked/ || /level=(error|fatal)/ { print }' "$gc_log"

    if [[ "$REGISTRY_READ_ONLY_CHANGED" == true ]]; then
        log "Restoring registry write mode..."
        restore_registry_write_mode
    fi

    "${CURL[@]}" --fail --retry 6 --retry-connrefused --retry-delay 1 \
        "${REGISTRY_URL}/v2/" >/dev/null ||
        die "Registry did not become ready after garbage collection"

    registry_pod="$(ready_registry_pod)"
    "${KUBECTL_COMMAND[@]}" -n container-registry exec "$registry_pod" -- \
        du -sh /var/lib/registry
}

if [[ "$RUN_GARBAGE_COLLECTION" == true ]]; then
    # Fail before deleting manifests if GC cannot identify the registry configuration.
    registry_pod="$(ready_registry_pod)"
    registry_config="$(registry_gc_config "$registry_pod")"
fi

for repository in "${REPOSITORIES[@]}"; do
    delete_repository_manifests "$repository"
done

log "Manifest deletion complete."

if [[ "$RUN_GARBAGE_COLLECTION" == true ]]; then
    run_registry_garbage_collection "$registry_config"
else
    log "Disk space is not reclaimed until garbage collection runs."
    log "Use --apply --garbage-collect during a registry maintenance window."
fi
