# 国家旗帜

通过 `--update-game-data` 手动更新时，测试机从本机 `data/flag.trs` 和游戏程序读取旗杆、旗面、镶边、各国徽饰与国家配色，写入 `data/game-snapshot.sqlite3`。日常绘制使用快照里的图层，按当前回合的模组加载顺序应用 `#color` 和 `#secondarycolor` 后再组合，不写入存档。

此目录的 102 面 PNG 来自 Illwinter Game Design 的 [Dominions 6 官方手册第 241–242 页国家索引](https://www.illwinter.com/dom6/dom6manual.pdf#page=241)，文件名使用 Dom6Tester 国家数据库中的编号。地图无法读取本机旗帜时使用这些手册图标。手册没有对应图标时使用带国家编号的替代旗。晚期 Žemaitija 的旗帜可从支持该国的本机游戏读取。
