"""The novels that the search knows on Blogspot blogs. Read by novels/sources/blogspot.py and,
for what the blogs got since, blogspot_live.py.

Blogs have no search that finds a novel, so the list is here: title, other names, the contents page
(facts only). A title here is also the novel's name when its page has none of its own.

Every page was read with blogger_list and accepted on 2026-12-20 (Kumo Desu ga's live only). Nothing is
left out for what a novel is or says: no such filter is right every time (user, 2026-12-22), and a
pasted link works for every novel anyway. Only duplicates are left out.
`page`: the contents page with the beginning of the story, as blogspot.py _post writes it.
"""
from __future__ import annotations

from typing import NamedTuple, Tuple

from novels.sources import LIGHT, WEB


class Novel(NamedTuple):
    title: str
    page: str
    form: str = ""  # "" where the page does not say what was translated
    others: Tuple[str, ...] = ()


# Call their translations machine translations that were edited.
AI = frozenset({"fromtheangeltranslations.blogspot.com"})

# Where a blog lists its novels: one request each. "/feeds/": its static pages, the newest first (Blogger cuts a
# long answer); a blog's front page: the menu; else the links of that page. Not here: hermitranslation and
# wuchangjie have one novel each, lintasninjanovel's lists are of Indonesian translations.
_FEED = "/feeds/pages/summary?alt=json&redirect=false&max-results=150&orderby=published"
BLOGS: Tuple[str, ...] = (
    "https://ninjacrosstranslation.blogspot.com/p/web-novel-projects.html",
    "https://ninjacrosstranslation.blogspot.com/p/light-novel-projects.html",
    "https://dhh-workshop.blogspot.com" + _FEED,
    "https://bltranslation.blogspot.com/p/projects.html",
    "https://barnnn.blogspot.com" + _FEED,
    "https://turb0translation.blogspot.com/p/projects.html",
    "https://soupytranslations.blogspot.com" + _FEED,
    "https://exploreandtry.blogspot.com" + _FEED,
    "https://fromtheangeltranslations.blogspot.com" + _FEED,
    "https://pale-mirror-translations.blogspot.com/p/blog-page_28.html",
    "https://wyrdtranslations.blogspot.com" + _FEED,
    "https://www.sousetsuka.com/",
)

# Pages that the live part must not bring back: the second page of a novel that is in NOVELS.
HIDDEN = frozenset({
    "ninjacrosstranslation.blogspot.com/2023/07/yumemiru-danshi-wa-genjitsushugisha-web.html",  # chapters 51-210
})

NOVELS: Tuple[Novel, ...] = (
    Novel("Yumemiru Danshi wa Genjitsushugisha", "lintasninjanovel.blogspot.com/2024/10/yumemiru-danshi-wa-genjitsushugisha-wn.html", WEB, ("The Dreaming Boy Is a Realist", "Yume Miru Danshi wa Genjitsushugisha", "My Dreamy Realist", "夢見る男子は現実主義者")),
    Novel("Cinderella wa Sagasanai.", "ninjacrosstranslation.blogspot.com/2022/02/cinderella-wa-sagasanai-web-novel.html", WEB,
          ("Cinderella Found Her Prince", "I Don't Look For Cinderella", "シンデレラは探さない。")),
    Novel("Watashi no Houga Saki ni Suki Dattanode.", "ninjacrosstranslation.blogspot.com/2022/02/watashi-no-houga-saki-ni-suki-dattanode.html", LIGHT,
          ("I Liked Him First", "私のほうが先に好きだったので。")),
    Novel("Genjitsu de Rabukome Dekinai to Dare ga Kimeta?", "ninjacrosstranslation.blogspot.com/2024/12/genjitsu-de-rabukome-dekinai-to-dare-ga.html", LIGHT,
          ("RabuDame", "Who Decided That I Can't Do Romantic Comedy in Reality?", "現実でラブコメできないとだれが決めた？")),
    Novel("You're My Belated Happiness", "dhh-workshop.blogspot.com/p/youre-my-belated-happiness.html", WEB, ("你是迟来的欢喜",)),
    Novel("Undefeated - League of Legends", "dhh-workshop.blogspot.com/p/gods-left-hand-prequel-to-secret.html", WEB, ("英雄联盟之谁与争锋",)),
    Novel("Love Sparked By a Bowl of Veggie Soup", "dhh-workshop.blogspot.com/p/love-by-soup.html", WEB, ("Love By Soup", "一碗咸菜汤引发的恋情")),
    Novel("When I Met You", "dhh-workshop.blogspot.com/p/when-i-met-you-author-shui-fu-shen-qing.html", WEB, ("当我遇见你",)),
    Novel("Simulcasting Love", "dhh-workshop.blogspot.com/p/simulcasting-love-author-shui-fu-shen.html", WEB, ("同声传爱",)),
    Novel("Fish Playing While Trapped in a Secret Room", "dhh-workshop.blogspot.com/p/fish-playing-while-trapped-in-secret.html", WEB, ("密室困游鱼",)),
    Novel("Tea of Summer", "dhh-workshop.blogspot.com/p/tea-of-summer-author-mo-bao-fei-bao-web.html", WEB, ("茗夏",)),
    Novel("The Most Majestic You", "dhh-workshop.blogspot.com/p/the-most-majestic-you.html", WEB, ("最璀璨的你",)),
    Novel("Starlight Has No Past", "dhh-workshop.blogspot.com/p/starlight-has-no-past.html"),
    Novel("Love Late", "bltranslation.blogspot.com/2013/06/delayed-love-by-lan-lin.html", "", ("Late for Love", "Delayed Love", "遲愛")),
    Novel("Cold Sands", "bltranslation.blogspot.com/2014/08/cold-sands-by-mu-yun-lan-qing.html", WEB, ("Beyond the Frore Dunes", "漠上寒沙")),
    Novel("How Dare You Attack My Support!", "bltranslation.blogspot.com/2018/03/how-dare-you-attack-my-support-by-liang.html", "", ("再打我辅助试试？",)),
    Novel("Spring Once More", "bltranslation.blogspot.com/2018/03/spring-once-more-by-da-feng-gua-guo.html", WEB, ("又一春",)),
    Novel("Turning the Corner to Love You", "bltranslation.blogspot.com/2019/02/going-out-of-way-to-love-you-by-mao-ye.html", "",
          ("Going Out of the Way to Love You", "拐个弯儿来爱你")),
    Novel("The Girl Who Ate the Death God", "barnnn.blogspot.com/p/the-girl-who-ate-death-god.html", "", ("Shinigami wo Tabeta Shoujo", "死神を食べた少女")),
    Novel("Yuri in Which the World Will End in Ten Days", "barnnn.blogspot.com/p/yuri-in-which-world-will-end-in-ten-days.html", WEB, ("10日後に世界が終わる百合",)),
    Novel("World Record", "turb0translation.blogspot.com/p/world-record.html", WEB),
    Novel("Kuzu Inou [Ondo wo Kaeru Mono] no Ore ga Musou suru made", "turb0translation.blogspot.com/p/kuzu-inou.html", WEB,
          ("Until I Who Possessed a Trash Talent [One Who Changes Temperature] Become Matchless",)),
    Novel("Thousand Face Demonic Concubine", "soupytranslations.blogspot.com/p/contents-page.html", "", ("TFDC",)),
    Novel("Why Not Soar, Your Majesty?", "soupytranslations.blogspot.com/p/wnsym-contents-page.html", "", ("WNSYM",)),
    Novel("Back to the Sixties: Farm, Get Wealthy & Raise the Cubs", "exploreandtry.blogspot.com/p/back-to-sixties.html", "", ("重回六零：种田发家养崽崽",)),
    Novel("Adored Koi in the 70s", "exploreandtry.blogspot.com/p/adored-koi-in-70s.html", "", ("团宠锦鲤在七零",)),
    Novel("Eldest Sister, Why Haven't You Married Yet", "exploreandtry.blogspot.com/p/elde.html", "", ("长姐怎么还没嫁人",)),
    Novel("Wonderful Life After Exchanging Fate", "exploreandtry.blogspot.com/p/wonderful-life-after-exchanging-fate.html", "", ("换命后的美好生活",)),
    Novel("When Green Tea Encounter Love Brain", "exploreandtry.blogspot.com/p/when-green-tea-meets-love-brain.html", "", ("当绿茶遇到恋爱脑",)),
    Novel("Transmigrated into Star's Hidden Wife", "exploreandtry.blogspot.com/p/transmigrated-into-stars-hidden-wife.html", "", ("穿成顶流的隐婚妻",)),
    Novel("70's Delicate Little Wife", "exploreandtry.blogspot.com/p/70s-delicate-little-wife.html", "", ("七零娇气小媳妇",)),
    Novel("The Shura Field After Little Palace Maid's Mind Got Leaked", "exploreandtry.blogspot.com/p/the-shura-field-after-little-palace.html", "",
          ("小宫女泄露心声后被修罗场了",)),
    Novel("Wu Chang Jie", "wuchangjie.blogspot.com/2021/03/table-of-contents.html", "", ("Impermanence", "无常劫")),
    Novel("The Chief Conductor's Strange Lover", "fromtheangeltranslations.blogspot.com/p/the-chief-conductors-strange-lover.html", WEB, ("指挥长的陌生爱人",)),
    Novel("A Psych Case Just Joined the Team", "fromtheangeltranslations.blogspot.com/p/a-psych-case-just-joined-team.html", WEB, ("队里来了个精分",)),
    Novel("Who Moved My Ashes", "pale-mirror-translations.blogspot.com/p/blog-page.html", WEB, ("谁动了我的骨灰坛",)),
    Novel("Begging the Heavens in Vain", "pale-mirror-translations.blogspot.com/p/blog-page_2.html", WEB, ("枉求仙",)),
    Novel("Wen Guan", "pale-mirror-translations.blogspot.com/p/reading-remnants-qi-xiao-huangshu.html", WEB, ("问棺",)),
    Novel("I Want to Pull My Bias", "wyrdtranslations.blogspot.com/p/i-want-to-pull-my-bias.html", WEB, ("최애를 뽑고 싶어",)),
    Novel("The Universe's Number One Healing Baby", "wyrdtranslations.blogspot.com/p/the-universes-number-one-healing-baby.html", WEB, ("宇宙第一治愈系幼崽",)),
    Novel("Salted Fish Zombie", "wyrdtranslations.blogspot.com/p/salted-fish-zombie.html", WEB, ("咸鱼小丧尸",)),
    Novel("The Beauty Regrets After Running Away with the Baby", "wyrdtranslations.blogspot.com/p/the-beauty-regrets-after-running-away.html", WEB, ("带球跑后大美人后悔了",)),
    Novel("Scepter Rose", "wyrdtranslations.blogspot.com/p/scepter-rose.html", WEB, ("权杖玫瑰[无限]",)),
    Novel("I Fell into the Game with Instant Kill", "wyrdtranslations.blogspot.com/p/ifitgwik.html", WEB, ("IFITGWIK", "즉사기 들고 게임 속으로")),
    Novel("Became an Infinite Game Beauty NPC", "wyrdtranslations.blogspot.com/p/became-infinite-game-beauty-npc.html"),
    Novel("My Fiancé Is in Love with My Little Sister", "hermitranslation.blogspot.com/p/index.html", WEB),
    Novel("Kamisama no Kago wo Kyohishitara?!", "www.sousetsuka.com/p/kamisama-no-kago-wo-kyohishitara.html", WEB, ("What Happens if I Decline God's Blessing?!",)),
    Novel("Ookami wa Nemuranai", "www.sousetsuka.com/p/blog-page.html", WEB, ("Okami wa Nemuranai", "The Wolf Never Sleeps", "狼は眠らない")),
    Novel("Shikkaku Mon no Saikyou Kenja", "www.sousetsuka.com/p/blog-page_38.html", WEB,
          ("The Strongest Sage With the Weakest Crest", "Shikkakumon no Saikyou Kenja", "失格紋の最強賢者")),
    Novel("Shinsetsu Nobu-san Isekai Ki", "www.sousetsuka.com/p/blog-page_6.html", WEB, ("New View - Nobu-san's Otherworld Chronicle",)),
    Novel("Skill? Nee yo Sonnamon! ~Fugusha-tachi no Saino Kaika~", "www.sousetsuka.com/p/skill-nee-yo-sonnamon-fugusha-tachi-no.html", WEB,
          ("Skill? I Got None of That Stuff! ~Blooming Talents of the Unfortunate~",)),
    Novel("Kino's Journey", "barnnn.blogspot.com/p/kinos-journey.html", LIGHT, ("Kino no Tabi", "キノの旅")),
    Novel("Kumo Desu ga, Nani ka?", "turb0translation.blogspot.com/p/blog-page.html", "", ("So I'm a Spider, So What?", "蜘蛛ですが、なにか？")),
    Novel("Death March kara Hajimaru Isekai Kyousoukyoku", "www.sousetsuka.com/p/web-novel-version-death-marching-to.html", WEB,
          ("Death March to the Parallel World Rhapsody", "Death Marching to the Parallel World Rhapsody", "デスマーチからはじまる異世界狂想曲")),
    Novel("Danjo no Yuujou wa Seiritsu suru? (Iya, Shinai!!)", "ninjacrosstranslation.blogspot.com/2025/02/danjo-no-yuujou-wa-seiritsu-suru-iya.html", LIGHT,
          ("Danjo no Yuujou wa Seiritsu suru?", "Is Friendship Possible Between Boys and Girls?", "男女の友情は成立する？（いや、しないっ!!）")),
    Novel("Tenkou-Saki no Seiso Karen na Bishoujo ga Mukashi Danshi to Omotte Issho ni Asonda Osananajimi Datta Ken",
          "ninjacrosstranslation.blogspot.com/2026/01/tenkou-saki-no-seiso-karen-na-bishoujo.html", WEB,
          ("Tenkou-saki no Seiso Karen na Bishoujo",)),
    Novel("God's Left Hand", "dhh-workshop.blogspot.com/p/gods-left-hand.html", WEB),
    Novel("Paradise Shift", "www.sousetsuka.com/p/paradise-shift.html", WEB),
    Novel("His Honey", "fromtheangeltranslations.blogspot.com/p/his-honey.html", WEB),
)
