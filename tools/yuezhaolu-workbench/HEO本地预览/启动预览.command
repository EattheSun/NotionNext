#!/bin/zsh
set -eu
here="${0:A:h}"
candidate="$here/../../../../天命工具/03-专项项目/月昭录博客建设维护/08-工作计划/2026-12-02-广州官网迁移预验收/完整HEO候选"
run="$HOME/Library/Caches/com.yuezhao.heo-preview"
mkdir -p "$run"
rsync -a --exclude=.next --exclude=.git --exclude=node_modules --exclude='.env*' "$candidate/" "$run/"
[[ -e "$run/node_modules" ]] || ln -s "$candidate/node_modules" "$run/node_modules"
mkdir -p "$run/pages/workbench/[id]"
cp "$here/article-layout.js" "$run/article-layout.js"
cp "$here/文章预览.js" "$run/pages/workbench/[id]/[version].js"
if [[ -f "$here/黑金排版.css" ]]; then cp "$here/黑金排版.css" "$run/public/workbench-article.css"; fi
cp "$here/文章排序.js" "$run/lib/db/workbench-post-order.js"
site_api="$run/lib/db/SiteDataApi.js"
sed 's/^export async function fetchGlobalAllData(/async function fetchCandidateSiteData(/' "$candidate/lib/db/SiteDataApi.js" > "$site_api"
cat "$here/站点配置.js" >> "$site_api"
/Users/yuezhao/.local/bin/node "$here/推荐设置适配.cjs" "$run"
/Users/yuezhao/.local/bin/node "$here/列表分页适配.cjs" "$run"
/Users/yuezhao/.local/bin/node "$here/备案页脚适配.cjs" "$run"
/Users/yuezhao/.local/bin/node "$here/导航组件适配.cjs" "$run"
cd "$run"
export NEXT_PUBLIC_FONT_AWESOME_PATH=/css/all.min.css
exec /Users/yuezhao/.local/bin/node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p 3299
