#!/bin/sh
proj_dir=$(dirname "$(readlink -f "$0")")

if [ -e "$proj_dir/.git" ]
then
    args=$(git -C "$proj_dir" show --format='%h %ci' | head -n1)
else
    args="0.14-dev"
fi

exec uv run poezio --custom-version "$args" "$@"
