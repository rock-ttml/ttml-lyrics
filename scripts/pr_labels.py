#!/usr/bin/env python3
"""给歌词 PR 自动打标签（参考 amll-ttml-db 的标签样式）。

标签（任意语言都覆盖，缺失的标签自动创建）：
  语言：汉语 / 日语 / 英语 / 韩语 / 粤语 / 吴语 / 四川话 / 东北话 / …（橙色，按歌词原文识别，可多个）
  逐字（蓝，带逐字时间轴）
  注音（青，带 x-roman 音译注音）+ 注音：<语言>（按 TTML Editor 多语言注音表，
    含中国方言：粤语/闽南语/客家话/吴语/蛮讲话/四川话/湘语/赣语/晋语/东北话/苗语/古苗语，
    及日语/韩语/俄语/越南语等全部注音语言，读 x-roman 的 xml:lang）
  翻译（紫，带 x-translation 翻译）
  多语言翻译（浅青，翻译有两种及以上语言时）
  歌词提交 / 歌词补正（绿/紫，新增文件 / 修改已有文件）
  已修改（橙，修改或覆盖已有歌词时与歌词补正一起打；fork 里是新增文件、
    但主仓已存在同名歌词的覆盖更新也算已修改，不再误打歌词提交）
  覆盖新版本（红，覆盖替换已有歌词的新版本时再加）
  简体 / 繁体（按原文简繁特征字识别，混排可两个都打；日语/韩语不打）
  元数据标签（只认 TTML/文件名里真实写着的，读不到不猜）：
  歌手：<歌手> / 专辑：<专辑>（ttm:artist/album 或文件名「歌名 - 歌手」）、
  对唱（v1+v2 声部）/ 合唱（v1000）/ 背景歌词（x-bg）/ 词曲作者（songwriters）

用法：
  pr_labels.py file.ttml [...]            # 只打印识别出的标签 JSON
  pr_labels.py --apply --repo owner/repo --pr N --status added|modified|both file.ttml [...]
                                          # 建缺失标签并打到 PR 上（需 GH_TOKEN 环境变量）
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

LABEL_DEFS = {
    "逐字": ("0969da", "带逐字时间轴"),
    "注音": ("1ca9c9", "带音译注音"),
    "翻译": ("8250df", "带翻译"),
    "多语言翻译": ("b7d8d8", "翻译含两种及以上语言"),
    "歌词提交": ("2da44e", "新增歌词文件"),
    "歌词补正": ("bf8700", "修改已有歌词文件"),
    "已修改": ("f66a0a", "修改或覆盖已有歌词（替换更新）"),
    "覆盖新版本": ("d1242f", "覆盖替换已有歌词的新版本"),
    "对唱": ("d6336c", "v1/v2 双声部对唱"),
    "合唱": ("7048e8", "带 v1000 合唱声部"),
    "背景歌词": ("1098ad", "带背景歌词"),
    "词曲作者": ("e8590c", "元数据带词曲作者"),
    "简体": ("2f81f7", "歌词原文为简体中文"),
    "繁体": ("db61a2", "歌词原文为繁体中文"),
}
LANG_LABEL_COLOR = "f2b880"
LANG_NAMES = {
    "zh": "汉语", "cmn": "汉语", "yue": "粤语", "ja": "日语", "ko": "韩语",
    "en": "英语", "ru": "俄语", "uk": "乌克兰语", "be": "白俄罗斯语",
    "bg": "保加利亚语", "sr": "塞尔维亚语", "mk": "马其顿语",
    "fr": "法语", "de": "德语", "es": "西班牙语", "pt": "葡萄牙语",
    "it": "意大利语", "nl": "荷兰语", "sv": "瑞典语", "da": "丹麦语",
    "no": "挪威语", "fi": "芬兰语", "pl": "波兰语", "cs": "捷克语",
    "sk": "斯洛伐克语", "hu": "匈牙利语", "ro": "罗马尼亚语",
    "el": "希腊语", "tr": "土耳其语", "vi": "越南语", "th": "泰语",
    "id": "印尼语", "ms": "马来语", "tl": "菲律宾语", "fil": "菲律宾语",
    "ar": "阿拉伯语", "fa": "波斯语", "ur": "乌尔都语", "he": "希伯来语",
    "hi": "印地语", "bn": "孟加拉语", "ta": "泰米尔语", "te": "泰卢固语",
    "kn": "卡纳达语", "ml": "马拉雅拉姆语", "gu": "古吉拉特语",
    "pa": "旁遮普语", "mr": "马拉地语", "ne": "尼泊尔语", "si": "僧伽罗语",
    "my": "缅甸语", "km": "高棉语", "lo": "老挝语", "ka": "格鲁吉亚语",
    "hy": "亚美尼亚语", "am": "阿姆哈拉语", "bo": "藏语", "mn": "蒙古语",
    "ug": "维吾尔语", "kk": "哈萨克语", "ky": "吉尔吉斯语", "tg": "塔吉克语",
    "uz": "乌兹别克语", "az": "阿塞拜疆语", "sw": "斯瓦希里语",
    "wuu": "吴语", "nan": "闽南语", "hak": "客家话", "hmn": "苗语",
    "cdo": "蛮讲话", "manjiang": "蛮讲话", "gan": "赣语", "hsn": "湘语", "cjy": "晋语",
    "sichuan": "四川话", "dongbei": "东北话", "gumiao": "古苗语",
    "lzh": "文言文", "la": "拉丁语",
}
# TTML Editor 多语言注音表（与工具 ROMAN_LANG_META 同步）：注音标签只认这些语言，
# 中国方言在前。四川话/东北话导出 tag 同为 cmn-Latn，靠声明/注音 lang 里的
# sichuan/dongbei 字样区分；蛮讲话 tag 为 cdo-Latn，古苗语 tag 为 hmn-Latn。
ROMAN_LANG_NAMES = {
    "yue": "粤语", "nan": "闽南语", "hak": "客家话", "wuu": "吴语",
    "cdo": "蛮讲话", "sichuan": "四川话", "hsn": "湘语", "gan": "赣语",
    "cjy": "晋语", "dongbei": "东北话", "hmn": "苗语", "gumiao": "古苗语",
    "zh": "普通话", "cmn": "普通话", "ja": "日语", "ko": "韩语",
    "ru": "俄语", "uk": "乌克兰语", "el": "希腊语", "ar": "阿拉伯语",
    "he": "希伯来语", "th": "泰语", "hi": "印地语", "fa": "波斯语",
    "mr": "马拉地语", "bg": "保加利亚语", "sr": "塞尔维亚语",
    "mk": "马其顿语", "be": "白俄罗斯语", "vi": "越南语", "id": "印尼语",
    "ms": "马来语", "tl": "菲律宾语", "fr": "法语", "de": "德语",
    "es": "西班牙语", "pt": "葡萄牙语", "it": "意大利语", "nl": "荷兰语",
    "sv": "瑞典语", "tr": "土耳其语", "pl": "波兰语", "cs": "捷克语",
    "da": "丹麦语", "fi": "芬兰语", "ro": "罗马尼亚语", "hu": "匈牙利语",
}
DIALECT_CODES = {"yue", "nan", "hak", "wuu", "cdo", "sichuan", "hsn", "gan",
                 "cjy", "dongbei", "hmn", "gumiao"}
# 简/繁特征字（源自 TTML Editor 简繁字表 ZH_S2T/ZH_T2S，只留单侧独有字）
SIMP_CHARS = set("万与丑专业丛东丝丢两严丧个丰临为丽举么义乌乐乔习乡书买乱争于亏云亘亚产亩亲亵亸亿仅仆从仑仓仪们价众优伙会伛伞伟传伡伣伤伥伦伧伪伫体余佣佥侠侣侥侦侧侨侩侪侬侭俣俦俨俩俪俫俭债倾偬偻偾偿傤傥傧储傩儿兑兖党兰关兴兹养兽冁内冈册写军农冯冲决况冻净凄准凉减凑凛几凤凫凭凯凶击凿刍划刘则刚创删别刬刭刹刽刾刿剀剂剐剑剥剧劝办务劢动励劲劳势勋勚匀匦匮区医华协单卖占卢卤卧卫却卺厂厅历厉压厌厍厐厕厘厢厣厦厨厩厮县叁参叆叇双发变叙叠台叶号叹叽吁吃后吓吕吗吣吨听启吴呐呒呓呕呖呗员呙呛呜咏咙咛咝咤咨咸响哑哒哓哔哕哗哙哜哝哟唇唛唝唠唡唢唤啧啬啭啮啯啰啴啸喂喷喽喾嗫嗳嘘嘤嘱噜嚣团园囱围囵国图圆圣圹场坏块坚坛坜坝坞坟坠垄垅垆垒垦垩垫垭垯垱垲垴埘埙埚堑堕塆墙壮声壳壶壸处备复够头夸夹夺奁奂奋奖奥妆妇妈妩妪妫姗姹娄娅娆娇娈娱娲娴婳婴婵婶媪媭嫒嫔嫱嬷孙学孪宁宝实宠审宪宫宽宾寝对寻导寿将尔尘尝尧尴尸尽层屃屉届属屡屦屿岁岂岖岗岘岚岛岩岭岳岽岿峃峄峡峣峤峥峦崂崃崄崭嵘嵚嵝巅巩巯币帅师帏帐帘帜带帧帮帱帻帼幂干并广庄庆床庐庑库应庙庞废庼廪开异弃弑张弥弪弯弹强归当录彟彦彨彻征径徕忆忏忧忾怀态怂怃怄怅怆怜总怼怿恋恒恳恶恸恹恺恻恼恽悦悫悬悭悮悯惊惧惨惩惫惬惭惮惯愠愤愦愿慑慭懑懒懔戆戋戏戗战戬戯户扑托执扩扪扫扬扰抚抛抟抠抡抢护报担拟拢拣拥拦拧拨择挂挚挛挜挝挞挟挠挡挢挣挤挥挦捝捞损捡换捣据掳掴掷掸掺掼揽揾揿搀搁搂搄搅携摄摅摆摇摈摊撄撑撵撷撸撺擜擞攒敌敚敛敩数斋斓斗斩断无旧时旷旸昙昵昼昽显晋晒晓晔晕晖暂暧术朴机杀杂权杠条来杨杩杰极构枞枢枣枥枧枨枪枫枭柜柠柽栀栅标栈栉栊栋栌栎栏树栖栗样栾桠桡桢档桤桥桦桧桨桩桪梦梼梾梿检棁棂椁椝椟椠椢椤椫椭椮楼榄榅榇榈榉榝槚槛槟槠横樯樱橥橱橹橼檩欢欤欧歼殁殇残殒殓殚殡殴毁毂毕毙毡毵氇气氢氩氲汇汉汤汹沟没沣沤沥沦沧沨沩沪泞泪泶泷泸泺泻泼泽泾洁洒洼浃浅浆浇浈浉浊测浍济浏浐浑浒浓浔浕涂涌涚涛涝涞涟涠涡涢涣涤润涧涨涩淀渊渌渍渎渐渑渔渗温游湾湿溁溃溅溆溇滗滚滞滟滠满滢滤滥滦滨滩滪漤潆潇潋潍潜潴澛澜濑濒灏灭灯灵灶灾灿炀炉炖炜炝点炼炽烁烂烃烛烟烦烧烨烩烫烬热焕焖焘煴熏爱爷牍牦牵牺犊状犷犸犹狈狝狞独狭狮狯狰狱狲猃猎猕猡猪猫猬献獭玑玙玚玛玮环现玱玺珐珑珰珲琎琏琐琼瑶瑷瑸璎瓒瓮瓯电画畅畴疖疗疟疠疡疬疭疮疯疱疴痈痉痒痖痨痪痫痳痴瘅瘆瘗瘘瘪瘫瘾瘿癞癣癫皂皑皱皲盏盐监盖盗盘眍眦眬睁睐睑瞆瞒瞩矫矶矾矿砀码砖砗砚砜砺砻砾础硁硕硖硗硙硚确硵硷碍碛碜碱礼祃祎祢祯祷祸禀禄禅离秃秆种秘积称秽秾稆税稣稳穑穞穷窃窍窎窑窜窝窥窦窭竖竞笃笋笔笕笺笼笾筑筚筛筜筝筹筼签筿简箓箦箧箨箩箪箫篑篓篮篯篱簖籁籴类籼粜粝粤粪粮粽糁糇糍紧絷縆纟纠纡红纣纤纥约级纨纩纪纫纬纭纮纯纰纱纲纳纴纵纶纷纸纹纺纻纼纽纾线绀绁绂练组绅细织终绉绊绋绌绍绎经绐绑绒结绔绕绖绗绘给绚绛络绝绞统绠绡绢绣绤绥绦继绨绩绪绫绬续绮绯绰绱绲绳维绵绶绷绸绹绺绻综绽绾绿缀缁缂缃缄缅缆缇缈缉缊缋缌缍缎缏缑缒缓缔缕编缗缘缙缚缛缜缝缞缟缠缡缢缣缤缥缦缧缨缩缪缫缬缭缮缯缰缱缲缳缴缵罂网罗罚罢罴羁羟羡翘翙翚耢耧耸耻聂聋职聍联聩聪肃肠肤肮肴肾肿胀胁胆胜胧胨胪胫胶脉脍脏脐脑脓脔脚脱脶脸腊腌腘腭腻腼腽腾膑膻臜舆舣舰舱舻艰艳艺节芈芗芜芦苁苇苈苋苌苍苎苏苧苹范茎茏茑茔茕茧荆荐荙荚荛荜荝荞荟荠荡荣荤荥荦荧荨荩荪荫荬荭荮药莅莱莲莳莴莶获莸莹莺莼萚萝萤营萦萧萨葱蒀蒇蒉蒋蒌蒏蓝蓟蓠蓣蓥蓦蔂蔷蔹蔺蔼蕰蕲蕴薮藓蘖虏虑虚虫虬虮虱虽虾虿蚀蚁蚂蚃蚕蚝蚬蛊蛎蛏蛮蛰蛱蛲蛳蛴蜕蜗蜡蝇蝈蝉蝎蝼蝾螀螨蟏衅衔补衬衮袄袅袆袜袭袯装裆裈裢裣裤裥褛褴襕见观觃规觅视觇览觉觊觋觌觍觎觏觐觑觞触觯訚詟誉誊讠计订讣认讥讦讧讨让讪讫训议讯记讱讲讳讴讵讶讷许讹论讻讼讽设访诀证诂诃评诅识诇诈诉诊诋诌词诎诏诐译诒诓诔试诖诗诘诙诚诛诜话诞诟诠诡询诣诤该详诧诨诩诪诫诬语诮误诰诱诲诳说诵诶请诸诹诺读诼诽课诿谀谁谂调谄谅谆谇谈谉谊谋谌谍谎谏谐谑谒谓谔谕谖谗谙谚谛谜谝谞谟谠谡谢谣谤谥谦谧谨谩谪谫谬谭谮谯谰谱谲谳谴谵谶豮贝贞负贠贡财责贤败账货质贩贪贫贬购贮贯贰贱贲贳贴贵贶贷贸费贺贻贼贽贾贿赀赁赂赃资赅赆赇赈赉赊赋赌赍赎赏赐赑赒赓赔赕赖赗赘赙赚赛赜赝赞赟赠赡赢赣赪赵赶趋趱趸跃跄跖跞践跶跷跸跹跻踊踌踪踬踯蹑蹒蹰蹿躏躜躯车轧轨轩轪轫转轭轮软轰轱轲轳轴轵轶轷轸轹轺轻轼载轾轿辀辁辂较辄辅辆辇辈辉辊辋辌辍辎辏辐辑辒输辔辕辖辗辘辙辚辞辟辩辫边辽达迁过迈运还这进远违连迟迩迳迹适选逊递逦逻遗遥邓邝邬邮邹邺邻郁郏郐郑郓郦郧郸酂酝酦酱酽酾酿采释里鉴銮錾钅钆钇针钉钊钋钌钍钎钏钐钑钒钓钔钕钖钗钘钙钚钛钝钞钟钠钡钢钣钤钥钦钧钨钩钪钫钬钭钮钯钰钱钲钳钴钵钶钷钸钹钺钻钼钽钾钿铀铁铂铃铄铅铆铇铈铉铊铋铌铍铎铏铐铑铒铓铔铕铖铗铘铙铚铛铜铝铞铟铠铡铢铣铤铥铦铧铨铩铪铫铬铭铮铯铰铱铲铳铴铵银铷铸铹铺铻铼铽链铿销锁锂锃锄锅锆锇锈锉锊锋锌锍锎锏锐锑锒锓锔锕锖锗锘错锚锛锜锝锞锟锠锡锢锣锤锥锦锧锨锩锪锫锬锭键锯锰锱锲锳锴锵锶锷锸锹锻锼锽锾锿镀镁镂镃镄镅镆镇镈镉镊镋镌镍镎镏镐镑镒镓镔镕镖镗镘镙镚镛镜镝镞镠镡镢镣镤镥镦镧镨镩镪镫镬镭镮镯镰镱镲镳镴镵镶长门闩闪闫闬闭问闯闰闱闲闳间闵闶闷闸闹闺闻闼闽闾闿阀阁阂阃阄阅阆阇阈阉阊阋阌阍阎阏阐阑阒阓阔阕阖阗阘阙阚阛队阳阴阵阶际陆陇陈陉陕陦陧陨险随隐隶隽难雇雏雠雳雾霁霉霡霭靓靔静靥鞑鞒鞯鞲韦韧韨韩韪韫韬韵页顶顷顸项顺须顼顽顾顿颀颁颂颃预颅领颇颈颉颊颋颌颍颎颏颐频颒颓颔颕颖颗题颙颚颛颜额颞颟颠颡颢颣颤颥颦颧风飏飐飑飒飓飔飕飖飗飘飙飚飞飨餍饣饤饥饦饧饨饩饪饫饬饭饮饯饰饱饲饳饴饵饶饷饸饹饺饻饼饽饾饿馁馂馃馄馅馆馇馈馉馊馋馌馍馎馏馐馑馒馓馔馕马驭驮驯驰驱驲驳驴驵驶驷驸驹驺驻驼驽驾驿骀骁骂骃骄骅骆骇骈骉骊骋验骍骎骏骐骑骒骓骔骕骖骗骘骙骚骛骜骝骞骟骠骡骢骣骤骥骦骧髅髋髌鬓鬶魇魉鱼鱽鱾鱿鲀鲁鲂鲃鲄鲅鲆鲇鲈鲉鲊鲋鲌鲍鲎鲏鲐鲑鲒鲓鲔鲕鲖鲗鲘鲙鲚鲛鲜鲝鲞鲟鲠鲡鲢鲣鲤鲥鲦鲧鲨鲩鲪鲫鲬鲭鲮鲯鲰鲱鲲鲳鲴鲵鲶鲷鲸鲹鲺鲻鲼鲽鲾鲿鳀鳁鳂鳃鳄鳅鳆鳇鳈鳉鳊鳋鳌鳍鳎鳏鳐鳑鳒鳓鳔鳕鳖鳗鳘鳙鳚鳛鳜鳝鳞鳟鳠鳡鳢鳣鳤鸟鸠鸡鸢鸣鸤鸥鸦鸧鸨鸩鸪鸫鸬鸭鸮鸯鸰鸱鸲鸳鸴鸵鸶鸷鸸鸹鸺鸻鸼鸽鸾鸿鹀鹁鹂鹃鹄鹅鹆鹇鹈鹉鹊鹋鹌鹍鹎鹏鹐鹑鹒鹓鹔鹕鹖鹗鹘鹙鹚鹛鹜鹝鹞鹟鹠鹡鹢鹣鹤鹥鹦鹧鹨鹩鹪鹫鹬鹭鹮鹯鹰鹱鹲鹳鹴鹾麦麸黄黉黡黩黪黾鼋鼌鼍鼗鼹齐齑齿龀龁龂龃龄龅龆龇龈龉龊龋龌龙龚龛龟鿎鿏鿒鿔鿭")
TRAD_CHARS = set("丟丣並乗乹乾亁亂亙亝亞亱亷亾佇佈佔併來侖侶侷俁係俔俠俥俬俻倀倆倈倉個倐們倖倣倫倲倸偉偑側偵偽傌傑傖傘備傚傢傭傯傳傴債傷傾僂僅僉僊働僑僕僞僥僨僱價儀儁儂億儈儉儌儎儐儔儕儘償優儲儷儸儺儻儼兇兌兎兒兗兠內兩冄冊冐冑冪冺凈凍凜凢凱凴別刦刧刪刼剄則剉剋剎剏剗剙剛剝剮剳剴創剷剹劃劄劇劉劊劌劍劏劑劒劚効勁勅勌動務勛勝勞勢勦勩勱勳勵勸勻匟匭匯匱匲匳區協卹卻卽厀厙厠厤厭厰厲厴參叄叢吒吚吳吶呂呌呪咊咼員哶唄唕唘唚唸啎問啑啓啗啞啟啢啣喎喚喪喫喬單喲嗁嗆嗇嗊嗎嗚嗩嗶嘆嘍嘑嘓嘔嘖嘗嘜嘠嘩嘮嘯嘰嘵嘷嘸嘽噁噉噓噚噝噠噥噦噯噲噴噸噹嚀嚇嚌嚐嚕嚙嚥嚦嚨嚮嚲嚳嚴嚶囀囁囂囅囈囉囌囑囓囙囪圅圇國圍園圓圖團坿垜垻埡埰執堅堊堖堝堯報場塊塋塏塒塗塚塟塢塤塲塵塹墊墖墜墮墰墳墶墻墾壇壋壎壓壘壙壚壜壞壟壠壢壩壪壯壺壻壼壽夘夠夢夥夾奐奧奩奪奬奮奼妝妬妳妷姉姍姙姦姪姸娛婁婣婦婬婭媍媧媯媰媼媽媿嫋嫗嫰嫵嫺嫻嫿嬀嬃嬈嬋嬌嬙嬝嬡嬤嬪嬭嬰嬸嬾孃孋孌孫學孼孿宂宮寀寃寑寢實寧審寫寬寳寵寶尅將專尋對導尒尙尟尠尷屆屍屓屛屜屢層屨屬屭岅岡峝峯峴島峽崍崑崗崙崢崬嵐嵗嵾嶁嶃嶄嶇嶔嶗嶠嶢嶧嶨嶮嶸嶺嶼嶽巋巒巔巖巰巵巹帀帋帥師帬帳帶幀幃幇幑幓幗幘幙幚幟幣幫幬幹幾庫庻庽廁廂廄廈廎廐廕廚廝廟廠廡廢廣廩廬廳廵廹廻弒弔弳張強彆彈彌彎彔彙彞彠彥彫彲彿徃後徑從徠徧復徵徹怱怳恆恠恡恥悅悞悤悵悶悽惏惡惥惱惲惷惻愛愜愨愴愷愽愾慄態慍慘慙慚慟慣慤慪慫慮慳慴慶慺慼慽慾憂憇憊憍憐憑憒憖憚憤憫憮憲憶懇應懌懍懞懟懣懤懧懨懲懶懷懸懺懼懾戀戇戔戞戧戩戰戱戲戶戹扞抝拋拚挩挱挵挾捄捨捫捱捲掃掄掆掗掙掛採掽揀揑揚換揫揮揯揷揹搆搇搉損搖搗搤搥搨搯搵搶搾摃摑摜摟摯摳摶摺摻撈撏撐撓撝撟撡撣撥撦撫撲撳撻撾撿擁擄擇擊擋擓擔擕據擠擣擥擧擬擯擰擱擲擴擷擺擻擼擽擾攄攆攏攔攖攙攛攜攝攢攣攤攩攪攬攷敂敍敎敓敗敘敵數敺斂斃斆斕斬斷於旂旣旤旹旾昇昬時晉晝暈暉暘暢暫暱曄曆曇曉曏曖曠曡曨曬書會朞朢朧朮朶東杴枱枴柵柺査栁栞栢栰桒桮桺桿梔梘條梟梲棄棊棖棗棟棡棧棲棶椏椗椲椶椷椾楊楓楥楨業極榘榦榪榮榲榿構槍槓槕槤槧槨槮槳槶槼樁樂樅樑樓標樞樢樣樧樫樳樸樹樺樿橈橋橜機橢橫檁檉檔檜檟檢檣檮檯檳檸檻櫃櫈櫓櫚櫛櫝櫞櫟櫥櫧櫨櫪櫫櫬櫱櫳櫸櫻欄欅權欏欒欖欝欞欵欽歎歐歛歟歡歲歴歷歸歿殀殘殞殤殨殫殭殮殯殰殲殺殻殼毀毆毧毬毿氂氈氊氌氣氫氬氳氷氾汎汙汚決沒沖況泝洩洶浹涇涖涗涼淒淚淛淥淨淩淪淵淶淺渙減渢渦測渾湊湞湧湯湼溈準溝溫溮溳溼滄滅滌滎滙滛滬滯滲滷滸滻滾滿漁漊漚漢漣漬漲漵漸漿潁潄潑潔潙潚潛潤潯潰潷潿澀澁澆澇澐澗澠澤澦澩澮澱澾濁濃濄濇濕濘濚濛濜濟濤濧濫濰濱濶濺濼濾瀂瀅瀆瀇瀉瀋瀏瀕瀘瀝瀟瀠瀦瀧瀨瀰瀲瀾灃灄灋灑灕灘灝灠灡灣灤灧灩災為烏烖烴無煉煑煒煗煙煢煥煩煬煱熅熈熒熗熱熲熾燁燄燈燉燒燙燜營燦燬燭燴燶燻燼燾爍爐爗爛爭爲爺爾牀牆牋牎牐牓牕牘牠牴牽犖犛犢犧狀狥狹狽猂猙猨猶猻獁獃獄獅獎獘獧獨獪獫獮獰獱獲獵獷獸獺獻獼玀玅現琖琱琺琿瑇瑋瑒瑣瑤瑩瑪瑯瑲璉璡璢璣璦璫璯環璵璸璽璿瓊瓏瓔瓚甌甎甕甖甞產産甦甯畂畆畝畢畧畫畮異畱畵當疇疊疎疘疿痐痙痠痲痺痾瘂瘉瘋瘍瘓瘖瘞瘡瘧瘮瘲瘺瘻療癄癅癆癇癈癉癒癘癟癡癢癤癥癧癩癬癭癮癰癱癲發皁皐皚皜皰皷皸皺盃盇盌盜盞盡監盤盧盪眎眞眡眥眾睏睜睞睠睪瞇瞖瞘瞜瞞瞭瞶瞼矁矇矓矙矚矯砲硃硜硤硨硯碕碩碪碭碸確碼碽磑磚磟磠磣磧磯磽磾礄礆礎礙礦礪礫礬礱祕祘祿禍禎禕禡禦禪禮禰禱禿秈秊秌秖稅稈稉稏稜稟稬稭種稱稾穀穇穌積穎穠穡穢穤穨穩穫穭穽窓窩窪窮窯窰窵窶窺窻竄竅竇竈竊竝竢竪競筆筍筞筧筩筯筴箇箋箏箒箠節範築篋篔篛篠篤篩篳簀簍簑簒簞簡簣簫簮簷簹簽簾籃籌籐籔籙籛籜籟籠籤籩籪籬籮籲粃粧粵糉糝糞糧糰糲糴糶糹糾紀紂約紅紆紇紈紉紋納紐紓純紕紖紗紘紙級紛紜紝紡紥紬紮細紱紲紳紵紹紺紼紿絀終絃組絅絆絎絏結絕絛絝絞絡絢給絨絰統絲絳絶絹綁綃綆綈綉綌綏綐綑經綜綞綠綢綣綫綬維綯綰綱網綳綴綵綸綹綺綻綽綾綿緄緇緊緋緐緑緒緓緔緗緘緙線緜緝緞締緡緣緥緦編緩緬緯緱緲練緶緹緻縈縉縊縋縐縑縕縗縛縝縞縟縣縧縫縭縮縱縲縳縴縵縶縷縹總績繃繅繆繒織繕繖繙繚繞繡繢繦繩繪繫繭繮繯繰繳繸繹繼繽繾繿纇纈纊續纍纏纓纔纖纘纜缽罃罇罈罋罌罎罰罵罷罸羅羆羈羋羗羢羣羥羨義羶翄習翫翬翶翹翽耡耬耮聖聞聯聰聲聳聵聶職聹聽聾肅肎肐肧胷脃脅脇脈脗脛脣脩脫脹腁腎腖腡腦腫腳腸膃膓膕膚膞膠膩膽膾膿臈臉臋臍臏臕臘臙臚臝臟臠臢臥臨臯臺與興舉舊舖舘舩艙艢艤艦艪艫艱艷芲芻茘茲荊荳莊莖莢莧華菴菸萇萊萬萲萴萵葉葒著葠葤葦葯葷蒐蒓蒔蒕蒞蒼蓀蓆蓋蓡蓮蓯蓴蓽蔔蔕蔘蔞蔣蔥蔦蔭蕁蕆蕎蕒蕓蕕蕘蕚蕢蕩蕪蕭蕷蕿薀薈薊薌薑薔薘薟薦薩薳薴薵薹薺藍藎藝藥藪藭藶藹藺藼蘀蘄蘆蘇蘊蘋蘐蘓蘚蘞蘢蘤蘭蘺蘿虆處虛虜號虧虯蚘蛕蛺蛻蜆蜋蜖蜨蝕蝟蝦蝨蝯蝱蝸螄螎螞螡螢螮螻螿蟁蟄蟇蟈蟎蟣蟬蟯蟲蟶蟻蠁蠅蠆蠍蠏蠐蠑蠒蠔蠟蠣蠨蠭蠱蠶蠻衂衆衇衊術衕衚衛衝衞衺袞袟袵裊裌裏補裝裠裡製複褌褘褭褲褳褸褻襃襇襉襍襏襖襝襠襤襪襬襯襲襴覇覈覊見覎規覓覔視覘覡覥覦覩親覬覯覲覷覺覽覿觀觝觴觶觸訁訂訃計訊訌討訐訒訓訕訖託記訛訝訟訢訣訥訩訪設許訴訶診註証詁詆詎詐詒詔評詖詗詘詛詞詠詡詢詣試詩詫詬詭詮詰話該詳詵詶詼詿誄誅誆誇誌認誑誒誕誖誘誚語誠誡誣誤誥誦誨說説誰課誶誹誼誾調諂諄談諉請諍諏諑諒論諗諛諜諝諞諡諢諤諦諧諫諭諮諱諳諶諷諸諺諼諾謀謁謂謄謅謊謌謎謐謔謖謗謙謚講謝謠謡謨謫謬謭謳謹謾譁證譌譎譏譔譖識譙譚譜譟譫譭譯議譴護譸譼譽譾讀讁讅變讋讌讎讐讒讓讕讖讚讜讞豈豎豐豓豔豬豶貍貓貙貛貝貞貟負財貢貧貨販貪貫責貯貰貲貳貴貶買貸貺費貼貽貿賀賁賂賃賄賅資賈賉賊賑賒賓賕賙賚賛賜賞賠賡賢賣賤賦賧質賫賬賭賰賴賵賷賺賻購賽賾贄贅贇贈贊贋贍贏贐贓贔贖贗贛贜赬趂趕趙趨趲跡跥踁踐踫踰踴蹌蹏蹕蹟蹠蹣蹤蹧蹵蹺躂躉躊躋躍躎躑躒躓躕躚躡躥躦躪躭躳躶軀車軋軌軍軑軒軔軛軟軤軫軲軸軹軺軻軼軾較輅輇輈載輊輒輓輔輕輙輛輜輝輞輟輥輦輩輪輬輭輯輳輸輻輾輿轀轂轄轅轆轉轍轎轔轟轡轢轤辠辢辤辦辭辮辯農辳迴迻逈逕這連逥逩逬週進遉遊運過達違遙遜遞遠遡適遯遲遶遷選遺遼邁還邇邊邏邐郟郵鄆鄉鄒鄔鄖鄧鄭鄰鄲鄴鄶鄺酇酈酖酧醃醆醕醜醞醟醣醫醬醯醱醻醼釀釁釃釅釋釐釒釓釔釕釗釘釙針釣釤釦釧釩釬釵釷釹釺釾鈀鈁鈃鈄鈅鈈鈉鈍鈎鈐鈑鈒鈔鈕鈞鈡鈣鈥鈦鈧鈮鈰鈳鈴鈷鈸鈹鈺鈽鈾鈿鉀鉄鉅鉆鉈鉉鉋鉍鉑鉕鉗鉚鉛鉞鉢鉤鉦鉨鉬鉭鉳鉶鉸鉺鉻鉿銀銃銅銍銑銓銖銘銚銛銜銠銣銥銦銨銩銪銫銬銱銲銳銷銹銻銼鋁鋃鋅鋇鋌鋏鋒鋙鋝鋟鋣鋤鋥鋦鋨鋩鋪鋭鋮鋯鋰鋱鋶鋸鋼錁錄錆錇錈錏錐錒錕錘錙錚錛錟錠錡錢錦錨錩錫錮錯録錳錶錸錼鍀鍁鍃鍅鍆鍇鍈鍊鍋鍍鍔鍘鍚鍛鍠鍤鍥鍩鍫鍬鍰鍳鍵鍶鍺鍼鍾鎂鎄鎇鎊鎌鎔鎖鎗鎘鎚鎛鎡鎢鎣鎦鎧鎩鎪鎬鎭鎮鎰鎲鎳鎵鎶鎸鎻鎿鏃鏇鏈鏌鏍鏐鏑鏗鏘鏜鏝鏞鏟鏡鏢鏤鏨鏰鏵鏷鏹鏺鏽鐃鐋鐐鐒鐓鐔鐘鐙鐝鐠鐥鐦鐧鐨鐫鐮鐯鐲鐳鐵鐶鐸鐺鐿鑄鑈鑊鑌鑑鑒鑔鑕鑚鑛鑞鑠鑣鑤鑥鑭鑰鑱鑲鑵鑷鑹鑼鑽鑾鑿钁钂長門閂閃閆閈閉開閌閎閏閑閒間閔閘閙閡閣閤閥閧閨閩閫閬閭閱閲閶閹閻閼閽閾閿闃闆闇闈闊闋闌闍闐闒闓闔闕闖闚關闞闠闡闢闤闥阨阬陗陘陜陝陞陣陰陳陸陻陽陿隂隄隉隊階隕隖際隣隨險隯隱隴隷隸隻雋雖雙雛雜雞離難雲電霑霢霧霽靂靄靆靈靉靚靜靝靦靨靭靱鞀鞏鞝鞦鞵鞽韁韃韆韈韉韋韌韍韓韙韜韝韞韤韮韻響頁頂頃項順頇須頊頌頎頏預頑頒頓頗領頜頟頡頤頦頭頮頰頲頴頷頸頹頻頼頽顆顇顋題額顎顏顒顓顔願顙顛類顢顥顦顧顫顬顯顰顱顳顴風颭颮颯颱颳颶颸颺颻颼飀飃飄飆飈飛飜飠飢飣飤飥飩飪飫飭飯飱飲飴飼飽飾飿餁餃餄餅餈餉養餌餎餏餑餒餓餕餖餘餚餛餜餞餡館餬餱餳餵餶餷餹餺餻餼餽餾餿饁饃饅饈饉饊饋饌饍饑饒饗饜饝饞饢馬馭馮馱馳馴馹駁駈駐駑駒駔駕駘駙駛駝駟駡駢駭駰駱駸駿騁騂騅騌騍騎騏騐騖騙騣騤騧騫騭騮騰騶騷騸騾驀驁驂驃驄驅驊驌驍驏驕驗驘驚驛驟驢驤驥驦驪驫骯骽骾髈髏髒體髕髖髥髮鬀鬆鬉鬍鬚鬢鬥鬦鬧鬨鬩鬪鬮鬰鬱鬹魎魘魚魛魢魨魯魴魷魺鮁鮃鮊鮋鮍鮎鮐鮑鮒鮓鮚鮜鮝鮞鮣鮦鮪鮫鮭鮮鮳鮶鮺鯀鯁鯇鯉鯊鯒鯔鯕鯖鯗鯛鯝鯡鯢鯤鯧鯨鯪鯫鯰鯴鯷鯽鯿鰁鰂鰃鰆鰈鰉鰌鰍鰏鰐鰒鰓鰛鰜鰟鰠鰣鰥鰧鰨鰩鰭鰮鰱鰲鰳鰵鰷鰹鰺鰻鰼鰾鱂鱅鱈鱉鱒鱔鱖鱗鱘鱝鱟鱠鱣鱤鱧鱨鱭鱯鱷鱸鱺鳥鳧鳩鳬鳲鳳鳴鳶鳾鴆鴇鴈鴉鴒鴕鴛鴝鴞鴟鴣鴦鴨鴯鴰鴴鴷鴻鴿鵁鵂鵃鵐鵑鵒鵓鵜鵝鵞鵠鵡鵪鵬鵮鵯鵰鵲鵶鵷鵾鶄鶇鶉鶊鶓鶖鶘鶚鶡鶥鶩鶪鶬鶯鶲鶴鶹鶺鶻鶼鶿鷀鷁鷂鷄鷈鷉鷊鷓鷖鷗鷙鷚鷥鷦鷫鷯鷰鷲鷳鷴鷸鷹鷺鷽鸂鸇鸊鸌鸎鸏鸕鸘鸚鸛鸝鸞鹵鹹鹺鹻鹼鹽麗麥麩麪麫麯麴麵麼黃黌黏點黨黲黴黶黷黽黿鼂鼃鼇鼈鼉鼕鼴齊齋齎齏齒齔齕齗齙齜齟齠齡齣齦齧齪齬齲齶齷龍龎龐龑龔龕龜鿁鿐鿓")


def normalize_lang_tag(tag):
    """把声明/注音的 lang 归一成语言代码（方言别名与工具口径一致）。"""
    t = (tag or "").strip().lower().replace("_", "-")
    if not t:
        return ""
    for key, code in (("sichuan", "sichuan"), ("dongbei", "dongbei"),
                      ("gumiao", "gumiao"), ("manjiang", "cdo"), ("zhuji", "cdo"), ("cdo", "cdo"),
                      ("shaoxing", "wuu"), ("suzhou", "wuu"), ("shanghai", "wuu"),
                      ("yuebai", "wuu"), ("cantonese", "yue"), ("minnan", "nan"),
                      ("taiwanese", "nan"), ("hokkien", "nan"), ("hakka", "hak")):
        if key in t:
            return code
    base = t.split("-")[0]
    return {"iw": "he", "fil": "tl", "in": "id", "mww": "hmn",
            "min": "nan", "wu": "wuu"}.get(base, base)


# 文字系统 -> 默认语言代码（声明了具体语言时以声明为准）
SCRIPT_LANG = {
    "ja": "ja", "ko": "ko", "cyrillic": "ru", "th": "th", "ar": "ar",
    "hi": "hi", "he": "he", "el": "el", "hy": "hy", "ka": "ka",
    "bn": "bn", "ta": "ta", "te": "te", "kn": "kn", "ml": "ml",
    "gu": "gu", "pa": "pa", "my": "my", "km": "km", "lo": "lo",
    "si": "si", "am": "am", "bo": "bo", "mn": "mn",
}
MANAGED_PREFIXES = ("语言：", "注音：", "歌手：", "专辑：")
MANAGED_EXACT = set(LABEL_DEFS) | {"逐字翻译/音译"}


def local(tag):
    return tag.rsplit("}", 1)[-1]


def attr(el, name):
    for k, v in el.attrib.items():
        if local(k) == name:
            return v
    return None


def script_of(ch):
    o = ord(ch)
    if 0x3040 <= o <= 0x30FF or 0x31F0 <= o <= 0x31FF:
        return "ja"
    if 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF:
        return "ko"
    if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF:
        return "han"
    if 0x0400 <= o <= 0x04FF:
        return "cyrillic"
    for lo, hi, code in (
        (0x0E00, 0x0E7F, "th"), (0x0600, 0x06FF, "ar"), (0x0900, 0x097F, "hi"),
        (0x0590, 0x05FF, "he"), (0x0370, 0x03FF, "el"), (0x0530, 0x058F, "hy"),
        (0x10A0, 0x10FF, "ka"), (0x0980, 0x09FF, "bn"), (0x0B80, 0x0BFF, "ta"),
        (0x0C00, 0x0C7F, "te"), (0x0C80, 0x0CFF, "kn"), (0x0D00, 0x0D7F, "ml"),
        (0x0A80, 0x0AFF, "gu"), (0x0A00, 0x0A7F, "pa"), (0x1000, 0x109F, "my"),
        (0x1780, 0x17FF, "km"), (0x0E80, 0x0EFF, "lo"), (0x0D80, 0x0DFF, "si"),
        (0x1200, 0x137F, "am"), (0x0F00, 0x0FFF, "bo"), (0x1800, 0x18AF, "mn"),
    ):
        if lo <= o <= hi:
            return code
    if ch.isalpha() and o < 0x250:
        return "latin"
    return None


def base_lang(tag):
    return (tag or "").split("-")[0].lower()


def analyze(path):
    """返回 (原文语言集合, 翻译语言集合, 有注音, 有逐字, 注音语言集合, 简繁集合)。
    原文只看 body 正文行，不数标题/元数据，避免歌名歌手把语言带偏；
    注音/翻译另扫 head（transliteration/translation 层）与行内 x-roman。"""
    counts, trans_langs, declared, roman_langs = {}, set(), set(), set()
    zh_counts, raw_tags = [0, 0], set()  # [简体特征字, 繁体特征字]
    has_roman = has_word = False
    timed_spans = 0
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        text = open(path, encoding="utf-8", errors="ignore").read()
        for ch in re.sub(r"<[^>]+>", " ", text):
            s = script_of(ch)
            if s:
                counts[s] = counts.get(s, 0) + 1
            if ch in SIMP_CHARS:
                zh_counts[0] += 1
            elif ch in TRAD_CHARS:
                zh_counts[1] += 1
        root = None

    if root is not None:
        if attr(root, "lang"):
            declared.add(normalize_lang_tag(attr(root, "lang")))
            raw_tags.add(attr(root, "lang").lower())
        # head 层注音/翻译（逐段 transliteration 不在 body 行内）
        for e in root.iter():
            role, lt = attr(e, "role") or "", local(e.tag)
            if role == "x-roman" or lt == "transliteration":
                has_roman = True
                code = normalize_lang_tag(attr(e, "lang"))
                if code in ROMAN_LANG_NAMES:
                    roman_langs.add(code)
            elif lt == "translation" and attr(e, "lang"):
                parts = attr(e, "lang").lower().split("-")
                trans_langs.add("-".join(parts[:2]) if parts[0] == "zh" and len(parts) > 1 else parts[0])
        body = next((e for e in root.iter() if local(e.tag) == "body"), root)

        def walk(el):
            nonlocal has_roman, timed_spans
            role = attr(el, "role") or ""
            if role == "x-translation":
                lang = attr(el, "lang")
                if lang:
                    parts = lang.lower().split("-")
                    # zh-Hans / zh-Hant 算两种，其余按主语言
                    trans_langs.add("-".join(parts[:2]) if parts[0] == "zh" and len(parts) > 1 else parts[0])
                return
            if role == "x-roman":
                has_roman = True
                code = normalize_lang_tag(attr(el, "lang"))
                if code in ROMAN_LANG_NAMES:
                    roman_langs.add(code)
                return
            if local(el.tag) == "span" and attr(el, "begin"):
                timed_spans += 1
            if el.text:
                for ch in el.text:
                    s = script_of(ch)
                    if s:
                        counts[s] = counts.get(s, 0) + 1
                    if ch in SIMP_CHARS:
                        zh_counts[0] += 1
                    elif ch in TRAD_CHARS:
                        zh_counts[1] += 1
            for child in el:
                walk(child)
                if child.tail:
                    for ch in child.tail:
                        s = script_of(ch)
                        if s:
                            counts[s] = counts.get(s, 0) + 1
                        if ch in SIMP_CHARS:
                            zh_counts[0] += 1
                        elif ch in TRAD_CHARS:
                            zh_counts[1] += 1

        for p in body.iter():
            if local(p.tag) != "p":
                continue
            if attr(p, "lang"):
                declared.add(normalize_lang_tag(attr(p, "lang")))
                raw_tags.add(attr(p, "lang").lower())
            walk(p)
        has_word = timed_spans >= 10

    # 四川/东北注音 tag 同为 cmn-Latn、古苗同为 hmn-Latn：声明了方言就按方言记注音语言
    for generic, specific in (("cmn", {"sichuan", "dongbei"}), ("zh", {"sichuan", "dongbei"}),
                              ("hmn", {"gumiao"})):
        hit = declared & specific
        if generic in roman_langs and hit:
            roman_langs.discard(generic)
            roman_langs |= hit
    total = sum(counts.values()) or 1
    langs = set()
    if counts.get("ja", 0) >= 3:
        langs.add("ja")
    for script, code in SCRIPT_LANG.items():
        if script == "ja":
            continue
        if counts.get(script, 0) / total > 0.05:
            # 声明了同文字系统的具体语言（如西里尔的乌克兰语）就按声明
            same = {d for d in declared if d in LANG_NAMES and script == "cyrillic"
                    and d in ("ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg")}
            langs.update(same or {code})
    han = counts.get("han", 0)
    if han / total > 0.05 and "ja" not in langs:
        dialect = (declared | roman_langs) & DIALECT_CODES
        langs.update(dialect or {"zh"})
    latin = counts.get("latin", 0)
    if latin / total > 0.3 or (latin >= 20 and not langs):
        latin_declared = declared & {"en", "fr", "de", "es", "pt", "it", "nl",
                                      "sv", "da", "no", "fi", "pl", "cs", "sk",
                                      "hu", "ro", "tr", "vi", "id", "ms", "tl",
                                      "fil", "sw", "la"}
        langs.update(latin_declared or {"en"})
    if not langs and declared:
        langs = {d for d in declared if d in LANG_NAMES}
    scripts = set()
    for tag in raw_tags:
        if "hans" in tag or tag in ("zh-cn", "zh-sg"):
            scripts.add("简体")
        if "hant" in tag or tag in ("zh-tw", "zh-hk", "zh-mo"):
            scripts.add("繁体")
    simp_n, trad_n = zh_counts
    if simp_n + trad_n >= 3:
        minor, major = min(simp_n, trad_n), max(simp_n, trad_n)
        if minor >= 5 and minor / (simp_n + trad_n) >= 0.25:
            scripts.update(("简体", "繁体"))  # 简繁混排
        elif simp_n > trad_n:
            scripts.add("简体")
        elif trad_n > simp_n:
            scripts.add("繁体")
    return langs, trans_langs, has_roman, has_word, roman_langs, scripts


CHINESE_LANGS = {"zh", "cmn"} | DIALECT_CODES


def metadata_labels_for(path):
    """按歌曲元数据打标签：歌手/专辑/对唱/合唱/背景歌词/词曲作者。
    只认文件里真实写着的（ttm:artist/album、iTunes songwriters、
    声部 agent、x-bg），歌手读不到退回文件名「歌名 - 歌手」；
    专辑读不到不打，绝不猜。"""
    from pathlib import Path as _P
    p = _P(path)
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        text = ""
    def field(tag):
        m = re.search(r"<ttm:" + tag + r"\b[^>]*>([\s\S]*?)</ttm:" + tag + ">", text)
        if not m and tag == "album":
            m = re.search(r"<album\b[^>]*>([\s\S]*?)</album>", text)
        if not m:
            return ""
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", m.group(1))).strip()
    artist = field("artist")
    if not artist:
        stem = re.sub(r"[（(]\s*(?:内嵌\s*TTML|已处理|副本|copy)\s*[）)]\s*$",
                      "", p.stem, flags=re.I).strip()
        parts = re.split(r"\s+[-–—]\s+(?![^\[【]*[\]】])", stem, maxsplit=1)
        # PR 临时文件 1.ttml 这类无歌手文件名不打歌手标签
        if len(parts) > 1 and not re.fullmatch(r"\d+", parts[0]):
            artist = parts[1].strip()
    labels = []
    for prefix, value in (("歌手：", artist), ("专辑：", field("album"))):
        v = re.sub(r"\s+", " ", value or "").strip()
        if v and len(v) <= 40 and not re.search(r"[,，;；|/\\<>\"']", v):
            labels.append(prefix + v)
    agents = set(re.findall(r'<p\b[^>]*\bagent\s*=\s*"([^"]+)"', text)) | \
        set(re.findall(r"<p\b[^>]*\bagent\s*=\s*'([^']+)'", text))
    # agent 属性可能带命名空间前缀 ttm:agent，上面 \bagent 已覆盖
    if "v1" in agents and "v2" in agents:
        labels.append("对唱")
    if "v1000" in agents:
        labels.append("合唱")
    if re.search(r'role\s*=\s*["\']x-bg["\']', text):
        labels.append("背景歌词")
    if re.search(r"<songwriter\b", text):
        labels.append("词曲作者")
    return labels


def labels_for(paths, status=None, overwrite=False):
    if status == "overwrite":
        status, overwrite = "modified", True
    langs, trans, roman, word, roman_langs, scripts = set(), set(), False, False, set(), set()
    for p in paths:
        l, t, r, w, rl, sc = analyze(p)
        langs |= l
        trans |= t
        roman = roman or r
        word = word or w
        roman_langs |= rl
        scripts |= sc
    labels = [f"语言：{LANG_NAMES.get(c, c)}" for c in sorted(langs)]
    # 简/繁只给中文与中国方言歌词打，日语汉字/韩语汉字不误打
    if langs & CHINESE_LANGS and not (langs & {"ja", "ko"}):
        labels += [n for n in ("简体", "繁体") if n in scripts]
    if word:
        labels.append("逐字")
    if roman:
        labels.append("注音")
        labels += [f"注音：{ROMAN_LANG_NAMES[c]}" for c in sorted(roman_langs)]
    if trans:
        labels.append("翻译")
    if len(trans) >= 2:
        labels.append("多语言翻译")
    if status in ("added", "both"):
        labels.append("歌词提交")
    for p in paths:
        for name in metadata_labels_for(p):
            if name not in labels:
                labels.append(name)
    if status in ("modified", "both"):
        labels.append("歌词补正")
        labels.append("已修改")
        if overwrite:
            labels.append("覆盖新版本")
    return labels


def api(method, url, token, payload=None):
    req = urllib.request.Request(
        url, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def effective_status(repo, pr, token, fallback=None):
    """按 PR 实际文件判定 (added/modified/both, 是否覆盖新版本)。

    一键贡献覆盖已有歌词时，fork 分支里文件状态是 added（fork 没有该文件），
    但主仓 base 已存在同名文件——这种算已修改+覆盖新版本，不能只看文件状态。
    PR 正文写明「覆盖更新」同理。普通改文件只算已修改。查不到退回 status。"""
    base = f"https://api.github.com/repos/{repo}"
    code, pull = api("GET", f"{base}/pulls/{pr}", token)
    if code != 200:
        return fallback, fallback == "overwrite"
    base_sha = (pull.get("base") or {}).get("sha") or ""
    body = pull.get("body") or ""
    code, files = api("GET", f"{base}/pulls/{pr}/files?per_page=100", token)
    if code != 200 or not isinstance(files, list):
        if "覆盖更新" in body or "覆盖替换" in body:
            return "modified", True
        return fallback, fallback == "overwrite"
    has_added = has_modified = overwrite = False
    for f in files:
        name, st = f.get("filename") or "", f.get("status") or ""
        if not name.endswith(".ttml") or st == "removed":
            continue
        if st in ("modified", "renamed", "changed", "copied"):
            has_modified = True
        elif st == "added":
            quoted = urllib.parse.quote(name, safe="/")
            url = f"{base}/contents/{quoted}"
            if base_sha:
                url += f"?ref={base_sha}"
            code, _ = api("GET", url, token)
            if code == 200:  # 主仓已有同名歌词：覆盖新版本
                has_modified = overwrite = True
            else:
                has_added = True
    if "覆盖更新" in body or "覆盖替换" in body:
        has_modified = overwrite = True
    if has_added and has_modified:
        return "both", overwrite
    if has_modified:
        return "modified", overwrite
    if has_added:
        return "added", False
    return fallback, fallback == "overwrite"


def apply(repo, pr, labels, token):
    base = f"https://api.github.com/repos/{repo}"
    for name in labels:
        color, desc = LABEL_DEFS.get(name, (LANG_LABEL_COLOR, "歌词原文语言")
                                     if name.startswith("语言：")
                                     else ("d6336c", "歌手（歌曲元数据）")
                                     if name.startswith("歌手：")
                                     else ("7048e8", "专辑（歌曲元数据）")
                                     if name.startswith("专辑：")
                                     else ("0e8a9c", "注音语言（TTML Editor 多语言注音）"))
        code, _ = api("POST", f"{base}/labels", token,
                      {"name": name, "color": color, "description": desc})
        if code == 422:  # 已存在：校正颜色/说明到定义值（手动建的可能不对）
            quoted = urllib.parse.quote(name, safe="")
            api("PATCH", f"{base}/labels/{quoted}", token,
                {"new_name": name, "color": color, "description": desc})
        elif code != 201:
            print(f"建标签 {name} 返回 {code}", file=sys.stderr)
    # 标签冲突根治：不再 PUT 整表替换（读-写之间人工刚加的「批准合并」等标签会被整表覆盖抹掉）。
    # 只逐个删过期托管标签、增量添加新标签，人工标签全程不碰。
    code, issue = api("GET", f"{base}/issues/{pr}", token)
    current = [l["name"] for l in issue.get("labels", [])] if code == 200 else []
    stale = [n for n in current
             if (n in MANAGED_EXACT or n.startswith(MANAGED_PREFIXES))
             and n not in labels]
    for name in stale:
        quoted = urllib.parse.quote(name, safe="")
        api("DELETE", f"{base}/issues/{pr}/labels/{quoted}", token)
    add = [n for n in labels if n not in current]
    code = 200
    if add:
        code, _ = api("POST", f"{base}/issues/{pr}/labels", token, {"labels": add})
    final = [n for n in current if n not in stale] + add
    print(f"PR #{pr} 标签 -> {final} (HTTP {code})")
    return 0 if code in (200, 201) else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--repo")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--status", choices=["added", "modified", "both", "overwrite"])
    args = ap.parse_args()
    if not args.apply:
        print(json.dumps(labels_for(args.files, args.status), ensure_ascii=False))
        return 0
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not (token and args.repo and args.pr):
        print("缺 GH_TOKEN / --repo / --pr", file=sys.stderr)
        return 2
    status, overwrite = effective_status(args.repo, args.pr, token, args.status)
    return apply(args.repo, args.pr, labels_for(args.files, status, overwrite), token)


if __name__ == "__main__":
    sys.exit(main())
