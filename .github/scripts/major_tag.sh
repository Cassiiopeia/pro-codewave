#!/bin/sh
# v1 같은 메이저 태그를 관리한다: major_tag.sh v1.4.0
# 없으면 만든다. 이미 있으면 옮기는 것은 강제 push 이므로 MOVE_MAJOR_TAG=true 일 때만 한다.
set -eu
TAG="$1"
MAJOR="${TAG%%.*}"
[ "$MAJOR" = "$TAG" ] && exit 0
if [ -z "$(git ls-remote origin "refs/tags/$MAJOR")" ]; then
  git tag -f "$MAJOR" "$TAG^{commit}"
  git push origin "refs/tags/$MAJOR"
elif [ "${MOVE_MAJOR_TAG:-false}" = "true" ]; then
  git tag -f "$MAJOR" "$TAG^{commit}"
  git push -f origin "refs/tags/$MAJOR"
else
  echo "::warning::$MAJOR 태그를 옮기지 않았습니다. 옮기려면: gh variable set MOVE_MAJOR_TAG -b true 후 이 워크플로 재실행"
fi
