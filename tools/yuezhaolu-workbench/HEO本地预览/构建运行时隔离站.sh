#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
candidate=$(CDPATH='' cd -- "${1:?请提供完整 HEO 候选源码目录}" && pwd)
bundle=$(CDPATH='' cd -- "${2:?请提供已验收的公开包目录}" && pwd)
runtime=${3:?请提供尚未创建的隔离构建目录}
node_bin=${YUEZHAOLU_BUILD_NODE:-node}
dependencies=$(CDPATH='' cd -- "${YUEZHAOLU_BUILD_DEPENDENCIES:-$candidate/node_modules}" && pwd)
test "$("$node_bin" -p 'process.versions.node.split(".")[0]')" = 22
test "$("$node_bin" -p 'require(process.argv[1]).version' "$dependencies/next/package.json")" = 15.5.20
mkdir -m 700 -- "$runtime"
runtime=$(CDPATH='' cd -- "$runtime" && pwd)
rsync -a --exclude='/.next' --exclude='/.git' --exclude='/node_modules' --exclude='.env*' \
  --exclude='/public/media' --exclude='/public/rss' --exclude='/public/llms.txt' "$candidate/" "$runtime/"
ln -s -- "$dependencies" "$runtime/node_modules"
"$node_bin" "$here/公开选集页面适配.cjs" "$bundle" "$runtime"
cd "$runtime"
export NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_FONT_AWESOME_PATH=/css/all.min.css
"$node_bin" node_modules/next/dist/bin/next build
test -s .next/BUILD_ID
printf '隔离构建目录 %s\n构建标识 %s\n' "$runtime" "$(cat .next/BUILD_ID)"
