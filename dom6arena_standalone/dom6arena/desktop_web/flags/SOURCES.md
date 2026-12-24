# 国家旗帜

战役地图优先读取所选游戏目录中的 `data/flag.trs` 和游戏程序里的国家配色。测试机将旗杆、旗面、镶边和各国徽饰组合后显示，按当前回合的模组加载顺序应用 `#color` 和 `#secondarycolor`。这些素材在本机内存中处理，不写入存档。

此目录的 102 面 PNG 来自 Illwinter Game Design 的 [Dominions 6 官方手册第 241–242 页国家索引](https://www.illwinter.com/dom6/dom6manual.pdf#page=241)，文件名使用 Dom6Tester 国家数据库中的编号。地图无法读取本机旗帜时使用这些手册图标。手册没有对应图标时使用带国家编号的替代旗。晚期 Žemaitija 的旗帜可从支持该国的本机游戏读取。
