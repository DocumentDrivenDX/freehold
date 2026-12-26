ds4_weight_gate() {
    gate_label=$1
    gate_gguf=$2
    gate_meta=$3
    shift 3
    gate_skip=0
    gate_override=''
    gate_take_model=0
    gate_skip_values=0
    for gate_arg in "$@"; do
        if [ "$gate_take_model" = 1 ]; then
            gate_override=$gate_arg
            gate_take_model=0
            continue
        fi
        if [ "$gate_skip_values" -gt 0 ]; then
            gate_skip_values=$((gate_skip_values - 1))
            continue
        fi
        case "$gate_arg" in
            --) break ;;
            -h|--help|--version) gate_skip=1 ;;
            -m|--model) gate_take_model=1 ;;
            --model=*) gate_override=${gate_arg#--model=} ;;
            -m=*) gate_override=${gate_arg#-m=} ;;
            --listen|--coordinator) gate_skip_values=2 ;;
            -c|--ctx|--ctx-size|-n|--tokens|-t|--threads|-p|--host|--port|\
            --api-key|--alias|-ngl|--n-gpu-layers|--chdir|--trace|--vision|\
            --mtp-model|--mtp-draft|--mtp-margin|--dspark-confidence|\
            --batched-session|--mixed-prefill-quantum|--prefill-chunk|\
            --kv-disk-dir|--kv-disk-space-mb|--kv-cache-min-tokens|\
            --kv-cache-cold-max-tokens|--kv-cache-continued-interval-tokens|\
            --kv-cache-boundary-trim-tokens|--kv-cache-boundary-align-tokens|\
            --tool-memory-max-ids|--ssd-streaming-cache-experts|\
            --ssd-streaming-full-layers|--ssd-streaming-preload-experts|\
            --simulate-used-memory|--power|--dir-steering-file|\
            --dir-steering-ffn|--dir-steering-attn|--gpu-vram|--gpu-devices|\
            --backend|--role|--layers|--dist-prefill-chunk|--dist-prefill-window|\
            --dist-activation-bits|--transport|--rdma-device|--rdma-gid-index|\
            --debug-hash|--temp|--top-p|--min-p|--think-level) gate_skip_values=1 ;;
        esac
    done

    [ "$gate_skip" = 1 ] && return 0
    gate_default=$TASK_ROOT/ds4/$gate_gguf
    if [ -n "$gate_override" ]; then
        case "$gate_override" in
            /*) gate_path=$gate_override ;;
            *) gate_path=$TASK_ROOT/ds4/$gate_override ;;
        esac
        if ! [ "$gate_path" -ef "$gate_default" ] &&
            [ "$(python3 -I -c 'import os,sys; print("same" if os.path.realpath(sys.argv[1]) == os.path.realpath(sys.argv[2]) else "custom")' \
                "$gate_path" "$gate_default")" = custom ]; then
            printf '%s: note: custom model override %s is unverified; skipping the weight gate\n' \
                "$gate_label" "$gate_override" >&2
            return 0
        fi
    fi

    gate_sha=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["lfs"]["sha256"])' \
        "$TASK_ROOT/$gate_meta")
    if ! python3 "$TASK_ROOT/ops/verify_weight.py" "$gate_default" --sha256 "$gate_sha" --no-delete; then
        printf '%s: refusing to start; weight failed the SHA-256 gate\n' "$gate_label" >&2
        exit 1
    fi
}
