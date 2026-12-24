# Shared set-up for the graph-first examples. Sourced by each example script; not run on its own.
# Everything happens inside the folder the script runs in: a scratch git repository made from the
# synthetic project in project/, and a scratch HOME, so no user-level file is read or written.
set -u
EXAMPLE_DIR=$(pwd)
export HOME="$EXAMPLE_DIR/home"
mkdir -p "$HOME"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL="$HOME/.gitconfig"
export GIT_AUTHOR_NAME=example GIT_AUTHOR_EMAIL=example@example.invalid
export GIT_COMMITTER_NAME=example GIT_COMMITTER_EMAIL=example@example.invalid
export GIT_AUTHOR_DATE=2026-01-01T12:00:00Z GIT_COMMITTER_DATE=2026-01-01T12:00:00Z

# Make repo/: a git repository holding the synthetic project, one commit.
make_repo() {
    rm -rf repo
    cp -R project repo
    git -C repo init -q -b main
    git -C repo add -A
    git -C repo commit -q -m "the synthetic project"
}

# Print a command the way a shell trace does, run it, and show a non-zero exit status.
run() {
    printf '+'
    for arg in "$@"; do
        case $arg in
            *" "* | *"|"* | "") printf " '%s'" "$arg" ;;
            *) printf ' %s' "$arg" ;;
        esac
    done
    printf '\n'
    "$@" >"$EXAMPLE_DIR/.run-output" 2>&1
    status=$?
    # A claim's lease end is a clock time; it is masked so the checked output does not change by the hour.
    sed -E 's/until [0-9]{2}:[0-9]{2}/until HH:MM/g' "$EXAMPLE_DIR/.run-output"
    if [ "$status" -ne 0 ]; then
        echo "[exit $status]"
    fi
    return 0
}
