# Host backend for the pinned DwarfStar4 tree.
# Source this file, then call ds4_detect_backend. It sets:
#   DS4_BACKEND    metal | cuda | rocm
#   DS4_GPU_FLAG   --metal | --cuda | --rocm
#   DS4_JOBS       parallel make jobs
#
# Override the choice with MODEL_SERVING_BACKEND=metal|cuda|rocm.
# CUDA build:
#   CUDA_ARCH=sm_90                  explicit nvcc arch
#   MODEL_SERVING_CUDA_TARGET=spark  DGX Spark / GB10 (sm_121)
#   otherwise                        make cuda-generic (CUDA_ARCH=native)
# ROCm build:
#   ROCM_ARCH=gfx1151                passed through to make; default is gfx1151

ds4_detect_backend() {
    backend=${MODEL_SERVING_BACKEND:-}
    system=$(uname -s)

    if [ -z "$backend" ]; then
        if [ "$system" = Darwin ]; then
            backend=metal
        elif command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
            backend=cuda
        elif command -v rocminfo >/dev/null 2>&1 || command -v hipcc >/dev/null 2>&1; then
            backend=rocm
        elif command -v nvcc >/dev/null 2>&1; then
            echo "backend: nvcc is installed, but nvidia-smi does not see a GPU." >&2
            echo "backend: set MODEL_SERVING_BACKEND=cuda to build anyway." >&2
            return 1
        else
            echo "backend: no Metal, CUDA, or ROCm toolchain found." >&2
            echo "backend: macOS needs Xcode command-line tools." >&2
            echo "backend: NVIDIA needs the driver and CUDA toolkit (nvidia-smi, nvcc)." >&2
            echo "backend: AMD needs ROCm (hipcc or rocminfo). See SETUP.md." >&2
            return 1
        fi
    fi

    case "$backend" in
        metal)
            if [ "$system" != Darwin ]; then
                echo "backend: metal is only available on macOS." >&2
                return 1
            fi
            DS4_GPU_FLAG=--metal
            ;;
        cuda)
            if [ "$system" = Darwin ]; then
                echo "backend: the pinned DS4 tree has no CUDA build on macOS." >&2
                return 1
            fi
            DS4_GPU_FLAG=--cuda
            ;;
        rocm)
            if [ "$system" = Darwin ]; then
                echo "backend: the pinned DS4 tree has no ROCm build on macOS." >&2
                return 1
            fi
            DS4_GPU_FLAG=--rocm
            ;;
        *)
            echo "backend: MODEL_SERVING_BACKEND must be metal, cuda, or rocm." >&2
            return 1
            ;;
    esac

    DS4_BACKEND=$backend
    if [ "$system" = Darwin ]; then
        DS4_JOBS=$(sysctl -n hw.ncpu)
    else
        DS4_JOBS=$(nproc)
    fi
    echo "DS4 backend: $DS4_BACKEND ($DS4_GPU_FLAG)" >&2
}

# Build the binaries for the detected backend. Run from the workspace root
# after ds4_detect_backend. Uses the targets in the pinned DS4 Makefile.
ds4_make() {
    case "$DS4_BACKEND" in
        metal)
            make -C ds4 -j "$DS4_JOBS"
            ;;
        cuda)
            if [ "${MODEL_SERVING_CUDA_TARGET:-}" = spark ]; then
                make -C ds4 -j "$DS4_JOBS" cuda-spark
            elif [ -n "${CUDA_ARCH:-}" ]; then
                make -C ds4 -j "$DS4_JOBS" cuda "CUDA_ARCH=$CUDA_ARCH"
            else
                make -C ds4 -j "$DS4_JOBS" cuda-generic
            fi
            ;;
        rocm)
            if [ -n "${ROCM_ARCH:-}" ]; then
                make -C ds4 -j "$DS4_JOBS" rocm "ROCM_ARCH=$ROCM_ARCH"
            else
                make -C ds4 -j "$DS4_JOBS" rocm
            fi
            ;;
        *)
            echo "backend: call ds4_detect_backend before ds4_make." >&2
            return 1
            ;;
    esac
}
