"use strict";

// The numbered emblems are from the local res.trs atlas, 20 columns of 64px.
const Armory = (() => {
  const slots={"1-h wpn":"单手武器","2-h wpn":"双手武器",missile:"远程武器",shield:"盾牌",
    helm:"头盔",crown:"冠冕",armor:"护甲",boots:"靴子",misc:"饰品",barding:"坐骑护甲"};
  const levelName=n=>({9:"锻造 9 · 神器",11:"不可锻造",13:"唯一神器 · 不可锻造",15:"每国唯一 · 不可锻造"})[n] || "锻造 "+n;
  const subject=u=>(slots[u.type] || u.type)+" · "+levelName(u.level);
  const node=(tag,cls,text)=>{
    const el=element(tag,text);
    if (cls) el.className=cls;
    return el;
  };
  const sign=n=>n>0?"+"+n:String(n).replace("-","−");
  function emblem(index) {
    const el=node("i","cx-emblem");
    el.style.backgroundPosition=(index%20/19*100)+"% "+(Math.floor(index/20)/23*100)+"%";
    el.dataset.frame=String(index);
    el.setAttribute("aria-hidden","true");
    return el;
  }
  // The game renders unit traits, base stats and item modifiers in separate places.
  // Translate Inspector fields to those titles. An absent frame means text only.
  const shared={
    fireres:["火抗 #","Fire Resistant","Fire Resistance"], coldres:["冷抗 #","Cold Resistant","Cold Resistance"],
    shockres:["电抗 #","Shock Resistant","Shock Resistance"], poisonres:["毒抗 #","Poison Resistant","Poison Resistance"],
    acidres:["酸抗 #","Acid Resistant","Acid Resistance"], darkvision:["黑暗视觉 #%","Darkvision"],
    spiritsight:["灵视","Spirit Sight"], truesight:["真视","True Sight"], fear:["恐惧 #","Fear"],
    awe:["威仪 #","Awe"], berserk:["狂暴 #","Berserker"], regeneration:["再生 #%","Regeneration"],
    reinvigoration:["疲劳恢复 #","Reinvigoration"], researchbonus:["科研 +#","Adept Researcher","Research"],
    trample:["践踏","Trample"], swimming:["游泳","Swimming"],
    sailingshipsize:["航海","Sailing","Army Sail"], ambidextrous:["双巧手 #","Ambidextrous"],
    poisonarmor:["毒刺 #","Poison Barbs"], iceprot:["冰甲 #","Ice Armor"], fireshield:["火盾 #","Fire Shield"],
    supplybonus:["补给 +#","Supply Bonus"], mastersmith:["锻造等级 +#","Master Smith"],
    siegebonus:["攻城 +#","Siege Bonus","Siege Strength"], patrolbonus:["巡逻 +#","Patrol Bonus"],
    inspirational:["鼓舞 +#","Inspirational"], stormimmune:["风暴免疫","Storm Immunity"],
    woundfend:["抵御战伤 #","Affliction Resistance"], twistfate:["扭转命运","Twist Fate"],
    autodishealer:["治疗疾病 #","Disease Healer","Disease Healing"], stormpower:["风暴之力 #","Storm Power"],
    taskmaster:["监工 #","Taskmaster","Task Master"], invulnerable:["刀枪不入 #","Invulnerable","Invulnerability"],
    assassin:["刺客","Assassin"], heretic:["异端 #","Heretic"], inquisitor:["审判官","Inquisitor"],
    mason:["石匠","Mason"], scalewalls:["攀墙","Scale Walls"], pillagebonus:["劫掠 +#","Pillager","Pillage"],
    undreaming:["无梦 #","Undreaming"], unseen:["隐匿","Unseen"], fastcasting:["快速施法 #","Fast Casting"],
    nightmareaura:["梦魇光环 #","Nightmare Aura"], crossbreeder:["混种培育 +#","Adept Cross Breeder"],
    ivylord:["藤蔓召唤 +#","Ivy Lord","Awaken Vine Men Bonus"],
    fireempower:["火元素强化 +#","Fire Elemental Empowerment"], airempower:["气元素强化 +#","Air Elemental Empowerment"],
    waterempower:["水元素强化 +#","Water Elemental Empowerment"], earthempower:["土元素强化 +#","Earth Elemental Empowerment"]
  };
  const unitTraits={
    holy:["神圣","Sacred"], amphibian:["两栖","Amphibian"], pooramphibian:["弱两栖","Poor Amphibian"],
    aquatic:["水生","Aquatic"], undead:["亡灵","Undead"], demon:["恶魔","Demon"], animal:["动物","Animal"],
    inanimate:["无生命","Inanimate"], magicbeing:["魔法生物","Magic Being"], mindless:["无心智","Mindless"],
    immortal:["不朽","Immortality"], domimmortal:["神域不朽","Dominion Immortality"], immobile:["固定"],
    flying:["飞行","Flying"], ethereal:["虚体","Ethereal"], stealthy:["潜行 #","Stealthy"],
    blind:["失明","Blind"], neednoteat:["无需进食","Need not Eat"], wastesurvival:["荒地生存","Wasteland Survival"],
    forestsurvival:["森林生存","Forest Survival"], mountainsurvival:["山地生存","Mountain Survival"],
    swampsurvival:["沼泽生存","Swamp Survival"], glamour:["幻象","Glamour"], coldblood:["冷血","Cold Blooded"],
    bodyguard:["护卫 #","Bodyguard"], autohealer:["治疗 #","Healer"], heal:["自愈","Recuperation"],
    unique:["唯一"], skilledrider:["骑术 #","Skilled Rider"], mountmnr:["骑乘"],
    pierceres:["抗穿刺","Pierce Resistant"], slashres:["抗斩击","Slash Resistant"], bluntres:["抗钝击","Blunt Resistant"],
    heat:["灼热 #","Heat"], cold:["严寒 #","Chill"], snowmove:["雪地移动","Snow Move"], appetite:["食量 #","Gluttony"],
    undisciplined:["散漫","Undisciplined"], noheal:["无法自然恢复","Never Heals"], spiritform:["灵体","Spiritform"],
    ironvul:["畏铁 #","Iron Vulnerability"], saltvul:["畏盐 #","Vulnerability to Salt"], popkill:["屠戮人口 #","Population Killer"],
    incunrest:["动乱 +#","Causes Unrest"], poisoncloud:["毒云 #","Poison Cloud"], poisonskin:["毒皮 #","Poisonous Skin"],
    shapechange:["变形","Shape Changer"], illusion:["幻影","Illusion"], float:["浮空","Floating"],
    unsurr:["抗包围 #","Unsurroundable"], voidsanity:["虚空理智 #","Void Sanity"], slave:["奴隶","Slave"],
    formationfighter:["阵列战斗 #","Formation Fighter"], skirmisher:["散兵","Skirmisher"], smartmount:["聪慧坐骑 #","Smart Mount"],
    spellsinger:["咏唱者","Spell Singer"], castledef:["守城 +#","Castle Defence Bonus"], mobilearcher:["移动射击","Mobile Archer"],
    combatcaster:["战斗施法","Combat Caster"], diseaseres:["抗病 #","Disease Resistant"], uwdamage:["水下损伤 #%","Underwater Damage"],
    firepower:["火焰之力 #","Fire Power"], coldpower:["寒冰之力 #","Cold Power"], darkpower:["黑暗之力 #","Dark Power"],
    chaospower:["混乱之力 #","Chaos Power"], magicpower:["魔法之力 #","Magic Power"], deathpower:["死亡之力 #","Death Power"],
    beastmaster:["驯兽 #","Beastmaster"], reanimpriest:["亡灵祭司","Reanimator Priest"], spy:["间谍","Spy"],
    insane:["疯狂 #","Insane"], seduce:["诱惑","Seduction"], standard:["军旗 #","Standard"], animalawe:["动物威仪 #","Animal Awe"],
    sunawe:["日耀威仪 #","Sun Awe"], deathcurse:["死亡诅咒","Death Curse"], teleport:["传送","Teleport"],
    fearoftheflood:["惧水","Fear of the Flood"], damagerev:["伤害反转 #","Damage Reversal"],
    reformingflesh:["血肉重塑 #%","Reforming Flesh"], reconstruction:["重构 #%","Reconstruction"],
    uwregen:["水下再生 #%","Underwater Regeneration"], fixforgebonus:["锻造优惠 #","Forge Bonus"],
    diseasecloud:["传播瘟疫 #","Plague Carrier"], drake:["龙兽"], plant:["植物"], stonebeing:["石质"],
    waterbreathing:["赋予水下呼吸 #","Gift of Water Breathing"], douse:["猎血 +#","Blood Searcher"],
    bonusspells:["天生施法 #","Innate Spellcaster"], nobadevents:["占卜 #%","Fortune Teller"],
    stupid:["愚笨","Stupid"],
    trampswallow:["践踏吞噬","Swallow on Trample"], stunimmunity:["眩晕免疫","Stun Immunity"],
    digest:["消化 #"], aciddigest:["酸液消化 #"], acidshield:["酸液飞溅 #","Acid Splash"],
    polyimmune:["变形免疫","Polymorph Immunity"], petrificationimmune:["石化抗性 #%"],
    decayres:["腐朽免疫","Decay Immunity"], unteleportable:["不可传送","Unteleportable"],
    nofalldmg:["免疫坠落伤害"], noriverpass:["无法渡河","Cannot Pass Rivers"],
    ethtrue:["真正虚体 #%","Truly Ethereal"], invisible:["隐形","Invisible"], almostundead:["部分亡灵或恶魔","Part Undead/Demon"],
    corpseeater:["食尸 #","Corpse Eater"], deadhp:["每具尸体生命 +#"], maxdeadhp:["食尸生命上限 +#"],
    incorporate:["吸收 #"], hpoverflow:["生命可超上限"], undying:["不死 #"], corpsestitcher:["缝合尸体 #","Corpse Stitcher"],
    petrify:["石化攻击者"], entangle:["缠绕攻击者 #"], banefireshield:["灾火盾 #","Banefire Shield"],
    curseattacker:["诅咒攻击者 #","Curse Bestower"], spikebarbs:["尖刺 #","Spike Barbs"],
    bloodvengeance:["血之复仇 #","Blood Vengeance"], eyeloss:["夺目反击 #","Sight Vengeance"],
    curseluckshield:["命运编织 #","Fateweaving"], horrormark:["标记攻击者 #"], sleepaura:["睡眠光环 #","Sleep Aura"],
    slimer:["黏液 #","Slimer"], mindslime:["心灵黏液","Mind Slime"], overcharged:["过载 #","Overcharged"],
    bugreform:["虫群之躯 #","Swarm Body"], scarsouls:["灵魂伤痕 #%","Scar Souls"], disbelieve:["破幻光环 #","Disbelieve Aura"],
    falsedamagerecovery:["每轮恢复虚假伤害 #"], exhaustion:["疲劳累积 #","Exhaustion (%d, max to 150)"],
    uwheat:["水下灼热 #","Heat"], uwfireshield:["水下火盾 #","Fire Shield"], landenc:["陆地负重 +#","Land Encumbrance"],
    landdamage:["陆地伤害 #%"], deathfire:["死后火爆 #","Fire Explosion on Death"],
    deathparalyze:["死后麻痹爆发 #","Paralyzing Explosion on Death"], deathdiseaseexpl:["死后疫病爆发 #","Disease Explosion on Death"],
    deathpoisonexpl:["死后毒爆 #","Poison Explosion on Death"], deathshockexpl:["死后雷爆 #","Shock Explosion on Death"],
    deathslimeexpl:["死后黏液爆发 #","Slime Explosion on Death"], astralfetters:["星界镣铐","Astral Fetters"],
    comslave:["共鸣奴隶","Communion Slave"], commaster:["共鸣主人","Communion Master"],
    sabbathslave:["巫宴奴隶","Sabbath Slave"], sabbathmaster:["巫宴主人","Sabbath Master"],
    chorusslave:["合唱奴隶","Chorus Slave"], chorusmaster:["合唱主人","Chorus Master"],
    autoblessed:["自动祝福","Blessed"], blessbers:["受祝福时狂暴 #"], blessfly:["受祝福时飞行"],
    clumsy:["笨拙","Clumsy"], nothrowoff:["不会被甩下"], tightrein:["紧控坐骑","Tight Rein"],
    lanceok:["可用骑枪"], regainmount:["补充坐骑"], mounted:["骑乘"], mountedbeserk:["骑乘时狂暴"],
    nofriders:["骑手 ×#"], nofmounts:["坐骑 ×#"], mountiscom:["坐骑指挥"], nobarding:["不可佩坐骑护甲"],
    crownonly:["头部限冠冕"], nomovepen:["无护甲移动惩罚"], norange:["射击不停步"],
    growhp:["生命高于 # 变形"], shrinkhp:["生命低于 # 变形"], startaff:["初始战伤 #%"],
    springpower:["春季之力 #","Strength of the Spring"], summerpower:["夏季之力 #","Strength of the Summer"],
    fallpower:["秋季之力 #","Strength of the Autumn"], winterpower:["冬季之力 #","Strength of the Winter"],
    yearturn:["岁时之力 #","Power of the Turning Year"], powerofdeath:["死亡赋能 #","Power of Death"],
    divinebeing:["神性生物","Divine Being"], triplegod:["三位一体","Trinity"], divineins:["神启","Divine Insights"],
    shatteredsoul:["破碎灵魂 #%","Shattered Soul"], verystupid:["极愚笨","Very Stupid"], horrormarked:["恐怖印记","Horror Marked"],
    reincarnation:["转世 #%","Reincarnation"], leper:["收割者 #","Reaper"], plaguedoctor:["瘟疫医生 #","Plague Doctor"],
    raiseonkill:["击杀后复生亡者 #%","Reanimator"], reanimator:["被动复生亡者 #"], preanimator:["神圣复生 +#","Reanimation Bonus"],
    dreanimator:["死亡复生 +#","Reanimation Bonus"], carcasscollector:["收集尸骸 #","Carcass Collector"],
    slaver:["掳奴","Slaver"], cubmother:["幼兽之母","Cub-Mother"], elegist:["挽歌者 #","Elegist"],
    haltheretic:["压制异端 #","Halt Heretic"], corrupt:["腐化指挥官 #","Corruptor"], succubus:["梦中诱惑 #","Dream Seduction"],
    beckon:["诱入海中 #"], patience:["耐心 +#","Assassin"], minsizeleader:["指挥官最小体型 #","Minimum Leader Size"],
    sailingmaxunitsize:["载运体型上限 #"], homesick:["思乡 #","Homesickness"], defector:["叛离概率 #%"],
    falsearmy:["表观军力 +#","Veil Army"], popspy:["人口情报","Population Spy"], incprovdef:["省防组织 #","Defence Organizer"],
    spreaddom:["传播神域 #","Dominion Spreader"], spreadorder:["传播秩序","Spread Order"],
    spreadchaos:["传播混乱","Spread Chaos"], spreadgrowth:["传播生长","Spread Growth"], spreaddeath:["传播死亡","Spread Death"],
    bringeroffortune:["运势 +#","Bringer of Fortune"], resources:["提供资源 +#","Resource Bonus"],
    adeptsacr:["血祭 +#","Adept Sacrificer"], alchemy:["炼金 +#%","Alchemist"], makepearls:["培育珍珠 #","Pearl Cultivator"],
    onisummon:["鬼众召唤 #","Oni Summoner"], voidsum:["虚空召唤 #","Summoning Skill"], dragonlord:["驭龙 #","Dragon Master"],
    domsummon:["神域召唤","Dominion Monster Summoner"], domsummon2:["神域召唤 ½","Dominion Monster Summoner"],
    domsummon20:["神域召唤 ¹⁄₂₀","Dominion Monster Summoner"], summon:["召唤盟友","Summon Allies"],
    summon1:["每月召唤","Monster Summoner"], summon5:["每月召唤 ×5","Monster Summoner"],
    templetrainer:["神庙训练","Temple Trainer"], turmoilsummon:["混乱召唤"], wintersummon1d3:["冬季召唤 ×1d3"],
    onebattlespell:["开战施放"], landshape:["陆地形态"], watershape:["水下形态"], secondshape:["重伤形态"],
    firstshape:["原形"], forestshape:["森林形态"], plainshape:["普通形态"], prophetshape:["先知形态"],
    cleanshape:["变形治愈战伤"], twiceborn:["再生术形态"], lich:["巫妖形态"], animatemnr:["活化形态"],
    coridermnr:["同乘者"], xpshape:["经验达到 # 晋升","Promotion"], reformtime:["重塑需 # 个月"],
    startitem:["初始物品"], raiseshape:["复生形态"], mummify:["制成木乃伊","Mummify"], mummification:["殉葬伴侣"],
    indepspells:["独立势力科研 #"], offscriptresearch:["脚本外科研 #"], minprison:["最低封印"],
    coldrec:["招募所需寒冷 #"], heatrec:["招募所需炎热 #"],
    kokytosret:["冰狱归返 #%"], infernoret:["炼狱归返 #%"], allret:["异界归返 #%"],
    mindcollar:["溃逃时受伤 #"], insanify:["散播疯狂 #"], fortkill:["摧毁要塞 #%"],
    beartattoo:["魔法熊纹 #","Magic Bear Tattoo"], wolftattoo:["魔法狼纹 #","Magic Wolf Tattoo"],
    horsetattoo:["魔法马纹 #","Magic Horse Tattoo"], boartattoo:["魔法野猪纹 #","Magic Boar Tattoo"],
    snaketattoo:["魔法蛇纹 #","Magic Snake Tattoo"], guardianspiritmodifier:["守护灵 +#"],
    lamialord:["拉弥亚召唤 +#"], clockworklord:["发条造物 +#"], horrordeserter:["恐魔离去概率 #%"],
    thronekill:["摧毁王座 #%"], farthronekill:["隔堡摧毁王座 #%"], moralebonus:["士气 +#"],
    sorceryrange:["巫术射程 +#"], elementrange:["元素魔法射程 +#"], eyes:["眼睛 ×#"],
    startingaff:["初始战伤"], uncurableaffliction:["永久战伤"],
    stygianguide:["冥河向导 #","Stygian Guide"], heathensummon:["异教部族领主 #","Lord over Heathen Tribes"],
    fixedresearch:["固定科研 #"], magicstudy:["魔法调谐研究者","Magically Attuned Researcher"],
    drainimmune:["无视枯竭天平","Unhindered Researcher"], researchwithoutmagic:["非魔法研究者","Mundane Researcher"],
    slothresearch:["哲学家 #","Philosopher"], glamourman:["幻术操纵","Glamour Manipulator"],
    forgebonus:["锻造优惠 #%","Forge Bonus %"], iceforging:["寒冰锻造 #","Ice Forging"],
    foreignmagicboost:["异域魔法 +#"], uwpathboost:["水下魔法 +#"], randomspell:["随机施法 #%"],
    magicboostALL:["全道系 +#"], chaosrec:["混乱招募 #","Chaos Recruitment"], mountainrec:["山地招募优惠 #","Mountain Recruitment"],
    singlebattle:["仅参战一次"], reqtemple:["需要神庙"], reqlab:["需要实验室"], localsun:["视为太阳"],
    female:["女性"], horror:["恐怖生物"], wolf:["狼"], bird:["鸟类"], bug:["虫类"], aboleth:["底栖魔鱼"],
    nohof:["不可进入名人堂"], nowish:["不可许愿召来"], latehero:["最早登场回合 #"], autocompete:["强制参加竞技大会"]
  };
  const itemStats={
    att:["攻击 +#","Attack Skill"], def:["防御 +#","Defence Skill"], str:["力量 +#","Strength"],
    mr:["魔抗 +#","Magic Resistance"], prec:["精准 +#","Precision"], morale:["士气 +#","Morale"],
    hpbonus:["生命 +#","Hit Points"], mapmovebonus:["地图移动 +#","Map Move"], patience:["耐心 +#","Assassin Patience"],
    "ldr-n":["统率 +#","Leadership"], "ldr-m":["魔法统率 +#","Magic Command"], "ldr-u":["亡灵统率 +#","Undead Command"]
  };
  const itemTraits={
    quick:["迅捷","Quickness"], cursed:["无法卸下","Item cannot be removed"], curse:["诅咒佩戴者","Causes curse"],
    taint:["恐怖印记 #%","Tainted"], heavy:["沉重","Heavy"], nomount:["禁止骑乘","Cannot be used by mounted units"],
    bestowtomount:["赋予坐骑","Affects mount too"], strrequired:["力量要求 #","Strength required"],
    warning:["预警 #","Warning"], pen:["法术穿透 +#","Penetration"], slowaging:["减缓衰老 #%","Slows Down Aging"],
    aging:["加速衰老 #","Fast Aging"], returning:["受伤归返","Returning on Damage"], barkskin:["树皮术","Barkskin"],
    stoneskin:["石肤术","Stoneskin"], ironskin:["铁肤术","Ironskin"], eth:["虚体","Ethereal"], blur:["模糊","Blur"],
    wintermove:["雪地移动","Winter Move"], nofind:["无法拾取"], heataura:["灼热光环 #","Heat"],
    waterbreathing:["水下呼吸","Water Breathing"], armysize:["表观军力 +#","Perceived Army Size"],
    noforgebonus:["不享受锻造优惠","No Forge Bonus"], retinue:["随从","Retinue"], strikes:["攻击次数 #"],
    coldaura:["寒冷光环 #","Chill"], dancingweapon:["舞动武器"], extraarms:["额外手臂 #","Extra Arms"],
    noinanimate:["无生命者禁用","Cannot be used by inanimate beings"], nomindless:["无心智者禁用","Cannot be used by mindless"],
    airshield:["气盾 #%","Air Shield"], fixforge:["锻造优惠 #","Forge Bonus"], healer:["治疗 #","Healing"],
    protf:["防护力场 #","Protective Force"], stealth:["潜行 #","Stealth"], stealthb:["潜行 +#","Stealth Boost"],
    forest:["森林生存","Forest Survival"], mount:["山地生存","Mountain Survival"], waste:["荒地生存","Waste Survival"],
    swamp:["沼泽生存","Swamp Survival"], fly:["飞行","Flying"], giftofwater:["赋予水下呼吸 #","Gift of Water Breathing"],
    airbr:["空气呼吸","Air Breathing"], bless:["祝福","Bless"], luck:["幸运","Luck"], foolsluck:["愚者之幸","Fool's Luck"],
    disease:["佩戴者染病","Causes disease"], bers:["立即狂暴","Instant Berserk"], alch:["炼金 +#","Alchemy Bonus"],
    bloodsac:["献祭 +#","Sacrifice Bonus"], bloodsearcher:["猎血 +#","Blood Searcher"], swiftness:["迅敏 #%","Swiftness"],
    dragonmastery:["驭龙 #","Dragon mastery"], corpselord:["尸体构造 +#","Corpse construction Bonus"],
    lictorlord:["召唤执法官 +#","Lictor Summoning Bonus"], reanimH:["神圣复生 +#","Divine Reanimation Bonus"],
    reanimD:["仪式复生 +#","Ritual Reanimation Bonus"], reconst:["重构 #%","Reconstruction"],
    goldgen:["产金 #","Gold Production"], damagereversal:["伤害反转 #","Damage Reversal"],
    masterritualist:["仪式精通 #","Master Ritualist"], animalawe2:["动物威仪 #","Animal Awe"],
    curseattacker:["诅咒攻击者","Curses attacker"], invisibility:["隐形","Invisibility"], proudsteed:["骄傲坐骑","Proud Steed"],
    beauty:["美貌 +#","Beauty"], seduction:["诱惑 #","Seduction Ability"], dreamenhancer:["强化梦境 +#","Dream Enhancer"],
    xpgainpermonth:["每月经验 +#","Gain Experience"], diseasegrinder:["疾病化为死亡宝石","Convert Disease to Death Gems"],
    falsesupplies:["虚假补给 #","False Supplies"], glamourman:["幻术操纵","Glamour Manipulator"],
    extralife:["额外生命 #","Extra Life"], soulvortex:["灵魂漩涡","Soul Vortex"], disbelieve:["识破幻象 #","Disbelieve"],
    minsizetoequip:["最小体型 #","Size required"], maxsizetoequip:["最大体型 #","Maximum size"],
    flyingmapmove:["飞行速度 #","Fly Speed"], flyingmaxtotalsize:["部队飞行 #","Army Flight"]
  };
  const negative={
    fireres:"Susceptible to Fire", coldres:"Susceptible to Cold", acidres:"Susceptible to Acid",
    shockres:"Susceptible to Shock", poisonres:"Susceptible to Poison", researchbonus:"Inept Researcher",
    reinvigoration:"Exhaustion", inspirational:"Uninspiring", mastersmith:"Inept Smith", incunrest:"Reduces Unrest",
    formationfighter:"Bad Formation Fighter", patrolbonus:"Patrol Bonus negative", standard:"Detested",
    bringeroffortune:"Bringer of Misfortune", forgebonus:"Forge Bonus % negative"
  };
  const pathNames={F:"Fire",A:"Air",W:"Water",E:"Earth",S:"Astral",D:"Death",N:"Nature",G:"Glamour",B:"Blood",H:"Holy"};
  // The skill icons in misc.trs match these res.trs item modifiers pixel for pixel.
  const pathTitle=k=>k==="H"?"Priest":pathNames[k]+" Magic";
  const pathFrame=k=>CodexIcons.item[pathTitle(k)];
  const unitLinks=new Set(("mountmnr coridermnr shapechange landshape watershape firstshape secondshape forestshape "+
    "plainshape prophetshape twiceborn lich animatemnr xpshape domsummon domsummon2 domsummon20 summon summon1 "+
    "summon5 templetrainer turmoilsummon wintersummon1d3 slaver raiseshape mummify mummification").split(" "));
  const zeroTraits=new Set(["eyes","coldrec","heatrec"]);
  const battleSummon=/^(batstartsum|battlesum)(\d+(?:d\d+)?)$/;
  const scales={moregrowth:["死亡","生长"],moreorder:["混乱","秩序"],moreprod:["懒惰","生产"],
    moreheat:["寒冷","炎热"],moreluck:["厄运","幸运"],moremagic:["枯竭","魔法"]};
  const woundNames={4096:"失明",524288:"独眼",262144:"跛足"};
  const signature=new Set(["trampswallow","stunimmunity","trample","aciddigest","acidshield","digest","corpseeater"]);
  function traitSearch(keys=[]) {
    return keys.map(key=>{
      const [format="",name=""]=unitTraits[key] || shared[key] || [];
      const extra=key==="gemprod"?"每月宝石 Gem Generator":battleSummon.test(key)?"战斗召唤 开战召唤":"";
      return [key,format.replace(/\+?#%?/,""),name,extra].join(" ");
    }).join(" ");
  }
  function specialTraits(r,add) {
    for (const [key,value] of Object.entries(r)) {
      if (!value || value==="0") continue;
      const summon=key.match(battleSummon);
      if (summon) add(key,(summon[1]==="batstartsum"?"开战召唤":"战斗召唤")+" ×"+summon[2]);
      if (scales[key]) add(key,scales[key][Number(+value>0)]+"上限 +"+Math.abs(+value));
    }
    if (r.gemprod) {
      const gems=Array.from(r.gemprod.matchAll(/(\d+)([FAWESDNGB])/g),([,n,k])=>
        (k==="B"?"血奴":Codex.elements[k]+"宝石")+" ×"+n);
      if (gems.length) add("gemprod","每月"+gems.join("、"),"Gem Generator");
    }
    for (const [k,path] of Object.entries(pathNames)) {
      const lower=path.toLowerCase(), boost="magicboost"+k, gems="tmp"+lower+"gems";
      const range=lower+"range", attuned=lower+"attuned";
      if (+r[boost]) add(boost,Codex.elements[k]+"道系 "+sign(+r[boost]),pathTitle(k),CodexIcons.item);
      if (+r[gems]) add(gems,"临时"+Codex.elements[k]+"宝石 ×"+r[gems],"Temporary "+path+" Gems",CodexIcons.item);
      if (+r[range]) add(range,Codex.elements[k]+"系射程 "+sign(+r[range]),path+" Spell Range",CodexIcons.item);
      if (+r[attuned]) add(attuned,Codex.elements[k]+"系调谐 "+r[attuned]+"%");
    }
  }
  function traits(u,short=false) {
    const r=u.raw, item=u.kind==="relic", source=item?CodexIcons.item:CodexIcons.unit;
    const out=[];
    function add(key,label,name,table=source) {
      const index=table[name];
      out.push({key,label,name,index:index>=0?index:null});
    }
    function fields(dict) {
      for (const [key,[format,unitName,itemName]] of Object.entries(dict)) {
        // BaseU encodes Mindless as morale 50. Zero eyes is also meaningful.
        const v=key==="mindless" && +r.mor===50?1:+r[key];
        if (!v && !(zeroTraits.has(key) && r[key]!=null && r[key]!=="")) continue;
        let name=item?(itemName||unitName):unitName;
        if (!item && v<0 && negative[key]) name=negative[key];
        let label=format.replace("+#",sign(v)).replace("#",String(v));
        if (key==="reformtime") label=format.replace("#",String(v+3));
        if (key==="minprison") label=v===1?"至少沉睡":"必须囚禁";
        if (key==="summon" && +r.n_summon>1) label+=" ×"+r.n_summon;
        if ((key==="startingaff" || key==="uncurableaffliction") && woundNames[v]) label+=" · "+woundNames[v];
        if (!item && key==="holy" && +r.holycost>1) {
          name=+r.holycost===2?"Sacred 2":"Sacred 3+";
          label+=" ×"+r.holycost;
        }
        add(key,label,name);
      }
    }
    if (item) {
      fields(itemStats);
      for (const [k,path] of Object.entries(pathNames)) {
        if (+r[k]) add(k,Codex.elements[k]+" "+sign(+r[k]),pathTitle(k));
        const gem="tmp"+path.toLowerCase()+"gems", range=path.toLowerCase()+"range", income="g"+k.toLowerCase();
        if (+r[gem]) add(gem,"临时"+Codex.elements[k]+"宝石 ×"+r[gem],"Temporary "+path+" Gems");
        if (+r[income]) add(income,"每月"+(k==="B"?"血奴":Codex.elements[k]+"宝石")+" ×"+r[income],k==="B"?"Blood Slaves":path+" Gems");
        if (+r[range]) add(range,Codex.elements[k]+"系射程 "+sign(+r[range]),path+" Spell Range");
      }
      fields(shared);
      fields(itemTraits);
    } else {
      if (u.god) {
        add("startdom","神域 "+r.startdom,"Pretender God");
        if (r.pathcost) add("pathcost","新道 "+r.pathcost);
      }
      fields(unitTraits);
      fields(shared);
      specialTraits(r,add);
      if (r.trampswallow || r.stunimmunity) out.sort((a,b)=>signature.has(b.key)-signature.has(a.key));
      if (!short) {
        for (const [key,label,name] of [["leader","统率","Leadership "+CodexIcons.leadership[u.id]],
          ["magicleader","魔法统率","Magic Ldr"],["undeadleader","亡灵统率","Undead Ldr"]])
          if (+r[key]) add(key,label+" "+r[key],name,CodexIcons.stats);
      }
    }
    return out;
  }
  // Only reuse a unit explanation for an item that grants the same ability.
  // A sprite may be shared by unrelated effects, or even by opposite effects.
  const itemHelp={
    "Fire Resistance":"Fire Resistant","Cold Resistance":"Cold Resistant","Acid Resistance":"Acid Resistant",
    "Poison Resistance":"Poison Resistant","Shock Resistance":"Shock Resistant",Luck:"Lucky",Blur:"Blurred",
    "Winter Move":"Snow Move","Waste Survival":"Wasteland Survival","Task Master":"Taskmaster",
    "Dragon mastery":"Dragon Master","Curses attacker":"Curse Bestower",Invulnerability:"Invulnerable",
    "Siege Strength":"Siege Bonus","Awaken Vine Men Bonus":"Ivy Lord",Pillage:"Pillager",
    "Disease Healing":"Disease Healer","Convert Disease to Death Gems":"Disease Grinder",
    "Alchemy Bonus":"Alchemist",Invisibility:"Invisible",Stealth:"Stealthy",Research:"Adept Researcher"
  };
  function traitHelp(u,key,name) {
    if (!name || typeof CodexHelp==="undefined") return "";
    const raw=u.raw, n=Number(raw[key]);
    let effect=name;
    if (u.kind==="relic") {
      // Leadership on an item is a modifier, not a commander's capacity.
      if (name==="Leadership") return "";
      effect=n<0 && negative[key] || itemHelp[name] || name;
    } else if (key==="leader") effect="Leadership";
    const template=CodexHelp[effect];
    if (!template) return "";
    let args=[];
    if (/^(Fire|Shock|Cold|Acid|Poison) Resistant$/.test(effect)) args=[n,2*n];
    else if (effect.startsWith("Susceptible to ")) args=[Math.abs(n)];
    else if (effect==="Corpse Eater") args=[n,+raw.deadhp,+raw.maxdeadhp || 5000];
    else if (effect==="Immortality" || effect==="Dominion Immortality") args=[3+(+raw.reformtime || 0)];
    else if (effect==="Far Caster") args=[25];
    else if (["Leadership","Magic Ldr","Undead Ldr"].includes(effect)) args=[u.name,n];
    let invalid=false;
    const text=template.replace(/%[%ds]/g,token=>{
      if (token==="%%") return "%";
      const arg=args.shift();
      if (token==="%d"?!Number.isFinite(arg):!arg) invalid=true;
      return String(arg);
    });
    return invalid?"":text.replace(/\b1 months\b/,"1 month");
  }
  function tags(u,short=false,byId=null) {
    const box=node("div","cx-traits"), all=traits(u,short);
    const shown=short && all.length>6?all.slice(0,5):all;
    for (const {key,label,name,index} of shown) {
      const badge=node("span","cx-trait",label);
      if (index!==null) badge.prepend(emblem(index));
      const field=key==="mindless" && +u.raw.mor===50?"mor":key;
      const rawLabel=field+" · "+u.raw[field];
      const help=!short && traitHelp(u,key,name);
      if (help) {
        badge.tabIndex=0;
        badge.dataset.trait=key;
        badge.dataset.caption=label;
        badge.dataset.name=name.split(" (")[0].replace(/ negative$/,"");
        badge.dataset.field=rawLabel;
        badge.setAttribute("aria-description",help);
      } else {
        badge.title=[name,rawLabel].filter(Boolean).join("　");
      }
      if (!short && byId && u.kind==="unit") {
        const kind=key==="onebattlespell"?"spell":key==="startitem"?"relic":
          unitLinks.has(key) || battleSummon.test(key)?"unit":null;
        const id=key==="xpshape"?u.id+1:key==="startitem"?u.startingItem:+u.raw[key];
        const target=kind && byId[kind].get(id);
        if (target) badge.append(Codex.link(kind,id,target.name,target.name+" #"+id));
      }
      box.append(badge);
    }
    if (shown.length<all.length) box.append(node("span","cx-trait","+"+(all.length-shown.length)));
    return box;
  }
  function stats(u,short) {
    const r=u.raw, {defense:d,protection:p,missing}=u.combat;
    const section=node("div","cx-sheet"), grid=node("div","cx-stats");
    const s=CodexIcons.stats;
    const list=[
      [s["Hit points"],"生命",u.hp], [s.Protection,"防护",p.total,"天生 "+r.prot], [s["Defence Skill"],"防御",d.total,"基础 "+d.base],
      [s["Magic Resistance"],"魔抗",r.mr], [s.Strength,"力量",r.str],[s["Attack Skill"],"攻击",r.att],[s.Precision,"精准",r.prec],[s.Morale,"士气",r.mor],
      [s.Size,"体型",u.size],[s.Encumbrance,"负重",r.enc],[s["Combat Speed"],"行动点",r.ap],[s["Map Move"],"地图移动",r.mapmove]
    ];
    const breakdown=node("div","cx-breakdown");
    const controls=[];
    for (const [idx,label,value,base] of list.slice(0,short?8:12)) {
      const cell=node(base&&!short?"button":"div",base?"cx-derived":""), text=element("small",label);
      text.prepend(emblem(idx));
      cell.append(text,element("strong",value??"—"));
      if (base) {
        cell.append(element("em",base));
        if (!short) {
          controls.push(cell);
          cell.title="展开或收起防护与防御明细";
          cell.setAttribute("aria-expanded","false");
          cell.onclick=()=>{
            breakdown.hidden=!breakdown.hidden;
            for (const control of controls) control.setAttribute("aria-expanded",String(!breakdown.hidden));
          };
        }
      }
      grid.append(cell);
    }
    section.append(grid);
    if (!short) {
      const line=(label,fields)=>{
        const row=element("div");
        row.append(element("strong",label));
        for (const text of fields.filter(Boolean)) row.append(element("span",text));
        breakdown.append(row);
      };
      line("防护",["天生 "+r.prot,p.earth&&"土系 +"+p.earth,"身体 "+p.body,"头部 "+p.head,
        p.shield&&"盾牌 "+p.shield+"（格挡时）"]);
      line("防御",["基础 "+d.base,d.mounted&&"骑乘 +"+d.mounted,"武器 "+sign(d.weapons),
        "护甲 "+sign(d.armor),d.parry&&"格挡 +"+d.parry]);
      breakdown.append(element("small","按 Inspector 的基础装备估算，防护取身体 80% 与头部 20%。"));
      breakdown.hidden=true;
      section.append(breakdown);
    }
    if (missing.length) section.append(node("small","cx-missing",missing.join("、")+" 未收录，未计入面板"));
    return section;
  }
  function equipment(u) {
    const source=u.combat || u, onUnit=!!u.combat;
    const box=node("div","cx-armory");
    function column(title,idx) {
      const col=element("section"), h=node("h4","cx-label",title);
      h.prepend(emblem(idx));
      col.append(h);
      box.append(col);
      return col;
    }
    function row(col,gear,caption,values) {
      const entry=node("details","cx-gear"), summary=element("summary");
      const names=node("span","cx-gear-name");
      names.append(element("strong",gear.name),element("small",caption));
      summary.append(names);
      for (const [label,value] of values) {
        const stat=node("span","cx-gear-num");
        stat.append(element("small",label),element("b",value));
        summary.append(stat);
      }
      const body=node("div","cx-gear-info");
      const badges=node("div","cx-gear-flags");
      for (const flag of gear.flags) badges.append(element("span",flag));
      if (badges.childElementCount) body.append(badges);
      const grid=node("dl","cx-props");
      body.append(grid);
      const add=(label,value)=>{
        if (value!=null && value!=="") grid.append(element("dt",label),element("dd",value));
      };
      entry.append(summary,body);
      col.append(entry);
      return add;
    }
    const plus=(v)=>v?" "+sign(v):"";
    if (onUnit || source.weapons.length) {
      const col=column("武器",CodexIcons.stats["Attack Skill"]);
      if (!source.weapons.length) col.append(node("small","cx-unarmed","无武器"));
      for (const w of source.weapons) {
        const label=w.ranged?"精准":"攻击", times=w.attacks>1?" ×"+w.attacks:w.attacks<0?" · 每 "+(-w.attacks)+" 轮":"";
        const caption=[w.ranged?"远程":"近战",...w.flags.filter(f=>["斩击","穿刺","钝击","破甲","无视护甲"].includes(f))];
        if (w.effectId!==2) caption.push(w.effect);
        const dmg=onUnit?w.power:w.damage;
        const add=row(col,w,caption.join(" · ")+times,
          [[label,onUnit?w.hit:sign(w.att)],[w.effectId===3?"疲劳":"伤害",dmg??"特殊"]]);
        add("武器编号","#"+w.id);
        add(label+"修正",onUnit?w.attackBase+plus(w.att)+(w.penalty?" −"+w.penalty+"（多武器）":"")+" = "+w.hit:sign(w.att));
        const [num,den]=w.strength;
        const scale=!num?"不计力量":den===1?"力量":num===5?"力量 × 1.25":"力量 / "+den;
        if (dmg!==null) add("伤害构成",onUnit?w.damage+plus(w.bonus)+" = "+dmg+"（"+scale+"）":w.damage+" · "+scale);
        if (w.effectId!==2) add("特殊效果",w.effect+(dmg===null?" · 参数 "+w.argument:""));
        add("防御修正",sign(w.def));
        add("攻击频率",w.attacks>0?"每轮 "+w.attacks+" 次":"每 "+(-w.attacks)+" 轮 1 次");
        if (w.ranged) {
          add("射程",w.divisor?(onUnit?w.reach+" · ":"")+"力量 / "+w.divisor:w.range===1?0:w.range);
          add("弹药",w.ammo>=1000?"消耗疲劳 "+(w.ammo-1000):w.ammo || 12);
        } else {
          add("长度",w.length<0?"贴身（"+w.length+"）":w.length);
          if (w.ammo===1) add("使用次数","每战一次");
        }
        if (w.area) add("范围",w.area);
        for (const [name,effect] of [["命中附加",w.onHit],["造成伤害后",w.onDamage]]) if (effect)
          add(name,[effect.name+" #"+effect.id,effect.effect+(effect.damage==null?"":" "+effect.damage),...effect.flags].join(" · "));
        add("资源",w.resources);
      }
    }
    if (onUnit || source.armors.length) {
      const col=column("护甲",CodexIcons.stats.Protection);
      if (!source.armors.length) col.append(node("small","cx-unarmed","无护甲"));
      for (const a of source.armors) {
        const type=({4:"盾牌",5:"身甲",6:"头盔",8:"饰品"})[a.type];
        const caption=[type,"负重 "+a.enc,a.parry?"格挡 +"+a.parry:""].filter(Boolean).join(" · ");
        const add=row(col,a,caption,[[a.shield?"盾防":"防护",(a.shield||a.head||a.body)+a.general],["防御",sign(a.def)]]);
        add("护甲编号","#"+a.id);
        for (const [zone,n] of Object.entries(a.zones)) add(["","头部","躯干","手臂","腿部","盾牌","全身"][zone],n);
        if (a.body) add("身体防护",a.body);
        if (a.parry) add("盾牌格挡",sign(a.parry));
        add("防御修正",sign(a.def));
        add("负重",a.enc);
        add("资源",a.resources);
      }
    }
    return box;
  }

  function forge(u,compact,db,spellByName) {
    const panel=node("div","cx-forge"), cost=node("div","cx-materials");
    const r=u.raw;
    if (Object.keys(u.costs).length) {
      cost.append(element("small","锻造消耗"));
      for (const [k,n] of Object.entries(u.costs)) {
        const token=element("span",Codex.elements[k]+(k==="B"?"奴":"")+" ×"+n);
        token.prepend(Codex.miniature("gem",k));
        cost.append(token);
      }
      panel.append(cost);
    }
    const badges=tags(u,compact);
    if (badges.childElementCount) panel.append(badges);
    for (const [key,caption] of [["itemspell","赋予法术"],["startbattlespell","开战施放"],["autocombatspell","自动施放"]]) {
      if (!r[key]) continue;
      const line=node("div","cx-forge-line"), refs=spellByName.get(r[key].toLowerCase()) || [];
      line.append(element("small",caption));
      if (refs.length===1) line.append(Codex.spell(refs[0].id,refs[0].name));
      else if (refs.length>1) line.append(Codex.link("spell",null,r[key]));
      else line.append(element("span",r[key]));
      panel.append(line);
    }
    if (!compact && u.discounts.length) {
      const note=node("div","cx-forge-line");
      note.append(element("small","锻造优惠"),element("span",u.discounts.map(n=>db.nations[n]||"#"+n).join(" · ")));
      panel.append(note);
    }
    return panel;
  }
  return {slots,levelName,subject,emblem,pathFrame,stats,traits,traitSearch,traitHelp,tags,equipment,forge};
})();
