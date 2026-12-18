# 万物图鉴数据

此目录是本地离线资料包，运行时只读。来源是 [larzm42 / Dom6 Inspector](https://github.com/larzm42/dom6inspector/tree/68904be9da4a683e93ceff6ae457d430be2e43dd) 的 6.37 数据。版本、原始归档地址和 SHA-256 见 [source.json](source.json)。[LICENSE](LICENSE) 是随上游项目附带的许可证。Dominions 6 由 Illwinter Game Design 制作，游戏图片和说明保留原作者权利。本次打包用于本地查询，公开分发前另行核实素材许可。

`library.sqlite3` 的 source 表保存上游 gamedata、images、README 和 LICENSE。PNG 保持原始字节，其余文件使用 zlib 压缩。catalogue 是列表索引，book 按种类和编号保存条目。未执行或嵌入 Inspector 前端脚本。原版条目与生成战斗使用的 CSV 分开，招募估价沿用测试器的本地价格算法。

如需重建，在 dom6arena_standalone 目录运行以下命令，传入与 source.json 匹配的 GitHub 归档。

```sh
python3 -B -m dom6arena.inspector_build /path/to/dom6inspector.zip
python3 -B -m unittest discover -s tests -p test_inspector.py
```

升级数据时同时检查构建器的版本和提交号、表头、魔法道顺序、学派和效果编号。界面标示原版基础值，存档与 Mod 可能改变它们。

## 从本机游戏补录

从 dom6arena_standalone 目录运行以下命令。默认只读取文件，不运行游戏。第一条扫描同布局版本中新出现或改名的条目，输出与原始 Inspector 对比的 JSON，魔法道使用游戏原始编号，cost 使用原始值。第二条预览本次能验证的校订。第三条才会替换本项目单独的 game.json。重新启动 Dom6Tester 后读取新数据。

```sh
python3 -B -m dom6arena.inspector_game ../../Dominions6/dom6_mac --scan
python3 -B -m dom6arena.inspector_game ../../Dominions6/dom6_mac
python3 -B -m dom6arena.inspector_game ../../Dominions6/dom6_mac --write
```

也可传入同版的 Dominions6.exe 或 dom6_amd64。默认在程序同级的 data 目录读取 monster.trs，路径不同时可用 `--sprites` 指定。脚本用多个已知名称定位表，再校验编号、步长、名称和末尾标志。对齐失败时保留已有补录。若将来的版本再次增加条目或更改布局，先通过扫描核对并扩展导入器。没有后台自动更新。

当前补录包含 [6.38 版本新增仪式](https://steamcommunity.com/app/2511500?l=english) Summon Brine Bulls #1474、Brine Bull #4135、顺延的两个调试单位以及能交叉验证的体型、施法成本和效果次数修订。新增单位的基本属性和说明取自本机游戏程序，两张姿态图来自本机 monster.trs。调试单位沿用 Inspector 中与名称匹配的图片。原版单位名称、生命值及价格查询共享编号修正，避免把新召唤单位按调试单位计价。战斗结算、存档和 Mod 文件未改写。

校订只覆盖已验证的部分字段。新单位的全部特殊能力、地形条件、完整效果链及随机召唤规则没有自动还原。存档里的法术表表明该编号有记录，施法仍要满足法师、位置、宝石等条件。

## 英雄能力

`game.json` 的 `heroes` 字段保存 28 项英雄能力的英文名。编号顺序来自当前 Mac 版的连续名称与说明记录，Windows 和 Linux 版按同版名称集合核对。实测战报中编号 9 和 10 分别与 Heroic Precision、Heroic Endurance 的事件相符。存档中的能力强度直接展示原值。未知编号保留数字，战役名人堂排名不随军队移植。详见[跨局对战与单位状态](../../Next-Steps.md)。

## 物品、装备与图标

`armory.py` 从本地库读取 BaseI、武器、效果、护甲和部位表。物品按编号绑定装备，仅在说明文件名唯一匹配时引用介绍。[防护与防御](https://github.com/larzm42/dom6inspector/blob/68904be9da4a683e93ceff6ae457d430be2e43dd/scripts/DMI/MUnit.js#L1242-L1345)沿用 Inspector 6.37 的面板算法。身体和头部分别合并天生防护和护甲，再以 4 比 1 加权后取整。盾防在格挡时单列。默认装备与存档里实际携带的物品分开显示。测试用例覆盖深海之王，以及用 Dragon Helmet 替换 Sea King 默认 Crown 的情况。

`inspector_icons.py` 只读分析本地 arm64 版 `dom6_mac` 和 `data/res.trs`。它在物品属性表中按名称取图标，在单位特质与基础属性绘制处配对标签和图标。统率旗帜使用单位模板的统率等级。三处命名相似的效果可能使用不同图标。前端在 `armory.js` 中把 Inspector 字段与游戏标签对齐。无图标、未知或越界编号只显示文字。部分特质仅在战斗中出现，图标表收录它们不代表能从存档中观察到它们。

单位索引保留特质字段名，界面用相同的中文标签和游戏名称检索。士气为 50 时另记为无心智。践踏吞噬和眩晕免疫分别对应 `res.trs` 的第 160 和 318 帧。初始物品按单位和物品两表中的 `startitem` 关联。

金币和资源图标来自 `data/misc.trs` 的第 160 和 161 帧。[资源估算](https://github.com/larzm42/dom6inspector/blob/68904be9da4a683e93ceff6ae457d430be2e43dd/scripts/DMI/MUnit.js#L472-L545)把默认武器与每个护甲部位的最后一件装备相加，乘以资源体型再除以 3，加基础消耗后向下取整，最低为 1。骑手和坐骑分别计算再相加。装备缺失时不显示资源。金币优先使用库中已有的招募价。无国家招募记录时，按原版模板和推测身份计算的参考价只用于图鉴。

`codex-help.js` 保存本机游戏面板的英文说明。提取器从帮助面板引用的字符串中配对标题和正文，按能力名关联，正负修正分别匹配。统率提示来自军队编组界面，诅咒物品的卸下限制来自装备界面。物品只复用效果相同的特质说明。抗性、食尸和不朽等说明中的数字按图鉴模板代入，魔法物品上的数值只计算该物品自身的加成。

在 dom6arena_standalone 目录执行以下命令。第一条仅检查当前版本及资源，第二条更新随应用离线分发的 `codex-icons.js`、`codex-help.js`、`codex-icons.png` 和 `codex-costs.png`。启动应用无需重新提取。游戏更新后若校验失败，需要重新核对表结构、面板调用和单位编号。

```sh
python3 -B -m dom6arena.inspector_icons ../../Dominions6/dom6_mac
python3 -B -m dom6arena.inspector_icons ../../Dominions6/dom6_mac --write
python3 -B -m unittest discover -s tests -p test_armory.py
node --test tests/test_armory_icons.js
```

