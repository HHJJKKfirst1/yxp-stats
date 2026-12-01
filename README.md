# 弈仙牌 · S10 百家之道环境强度与真实 8 格成型阵（修复空槽普攻版）

- 在线地址：`https://hhjjkkfirst1.github.io/yxp-stats/`
- 核心修复：
  1. 完整保留 `usedCards` 中的 `0`（普通攻击空槽），不再把 `[黄雀, 金蝉/梅开, 气吞, 回响, 空, 空, 回响, 飞鸿]` 等空槽节奏阵错误压缩成 6 格。
  2. 为每套化神期高胜率成型阵附带官方 `ProjectUtils::EncryptRecordCode` 编码的真实 `gma...` 复盘代码，一键复制即可在游戏内【战绩 → 战绩代码】查看。
  3. 提供 6000+ / 4000+ / 3000+ 单角色综合排名与「角色 + 副职」强度榜，同步服务步步推演桌面助手「05 环境榜单」。

## 自动与手动刷新快照

- **前端 0 延迟实时跟随**：页面启动时优先直连上游 `https://raymondwrw.github.io/yxp-card-stats/data/` 最新快照，并在浏览器内结合 `data/meta_s10_fixed.json` 毫秒级还原空槽「普通攻击」与 `gma...` 复盘代码；离线自动回退本地镜像。
- **全量自主刷新（上游统计 + HuggingFace 最新对局分片 + 本地镜像修补 + 推送）**：

```bash
python pipeline/sync_all.py --shards 25 --sync-bot-cache --push
```
