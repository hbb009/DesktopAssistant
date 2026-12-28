"""Local English completions. Only explicit choices affect the ranking."""
from collections import defaultdict


# Earlier words win ties. Keep technical names in their conventional casing.
WORDS = """
can come could create change
computer company complete ComfyUI common communication community compare command comment
cross creative craft crop credit cream creation creator critical current customer
call color camera character control ControlNet cinematic cinema center close copy clear
check choose click code content custom connect case class city country child children
care carry cause catch certain chair chance channel chart chat ChatGPT cheap clean
client cloud coffee cold collection college commercial condition confirm contact continue
cost count course cover cut clear convert configuration contrast concept connection
construction culture cartoon chrome canvas composition correct combine component
clip clothing car card circle chain challenge continue choose cool cancel cache
Ctrl Ctrip ctypes ctags ctest
compress caption capture cat cartoon classic copywriting coordinate curve crystal
and are about all as at any after also always another again answer art artist
able above across action active actor actually add address adult advanced advice
against ago agree air allow almost along already although amazing among amount
animal animation anime angle Anima application app apple apply area around ask audio
available average away account activity assistant automatic appearance avoid arrange
architecture access asset aspect attention autumn age arm atmosphere attractive August
be but by because back before best better big been both between book bring build
business buy black blue background beautiful body bridge bright broken button begin
bad base basic beach become behind believe below beyond birth board box brother
brown building brush busy backup balance bag ball bank batch beginning bell bird
Blender blur bottom boy brand browser budget built bus baby beauty bicycle
do day design data different down did does during detail detailed digital draw
dark depth direction display drive driver download delete desktop development develop
date daughter deep describe description decide door document dog direct director
distance dream dynamic dress drop duration device default database difficult dinner
deal dear December difference drawing dramatic dust daily done doing double dance
everything every even end enough early example edit editor English effect environment
easy education eight else email empty engine enjoy enter error event ever experience
each earth east electronic energy equipment especially evening exactly excellent
expect explain export eye expression extra extreme edge engineer European exchange
for from first find free film file full family face fast final future front
follow four frame format feel few field figure filter finish five food friend
far father favorite February female fire floor flower focus form forward French
Friday fun function fine fixed flag flight flow fly Flux forest forget foot
fashion feature fantasy famous fabric fall field flat fog folder force fresh
get go good great give group game green girl glass global going gold golden
generate generation generator general garden gas getting gift goal Google graphic
gray ground guide gun guy grow GitHub GPU grade grand grass glasses geometry
have he his how here help home her high human hand head hair house hope
happy hard has had health hear hello him history hold hour however hundred
half happen heart heavy hotel hot height highlight highly holiday horizontal hero
if in is it into image information input important idea include inside internet
install import increase industry interest international issue icon illustration improve
individual interface item identity impact independent instead instruction intelligent
its Italian initial interactive interior island interesting interview imagine
just job join JavaScript Japan Japanese January June July journey jump JSON
know keep key kind keyboard knowledge kitchen kid king kick knee known
like look last long life little love light lighting line left list live local
language large late later learn learning less letter level library link load
location low landscape layout layer lens line lock logo LoRA lower lunch
make more my me most many much man model music main motion movie move
media message meeting menu mobile money morning mother mouse machine memory
male market material may maybe mean medical member metal method middle might
minute modern month must map March May Monday manage match mask maximum
mechanical Microsoft minimum monitor motorcycle mouth multiple muscle movement
new not now no need next name number night natural never network nice
national near news normal north note nothing November noise negative node
of on or one our other out over only open online order old office option
object often once operation original output own October offer outside ocean orange
people please place project program picture photo product part play point power
prompt professional process processing page position person portrait provide put
paper parent park pass pay phone plan possible present price problem public
performance perfect personal photograph photography platform practice press private
production profile purple path painting panel perspective physical player plugin
positive preview previous print printer progress protection Python package party
quality question quick quiet quite quickly queue quote
right real read run result red really ready record reference render realistic
room road reason request return remember remove report research resource
recent receive reduce region release remain replace response review rich role
running rain ratio recording reflection resolution rotate round rule
so she see some say should show set small same start system second sound
software search save school scene screen service state style support strong
something still such story since side space special social size short source
simple speed stop street studio subject skin sky shadow sharp shot single
safe Saturday science section select September server seven share six slow
snow standard student study summer Sunday surface switch send series settings
shape shift shoulder side silver soft speak sport spring square stable star
standing step store structure success sun super sure sweet symmetry sword
to the that this they there time take think two than their then these
text test tool today team tell thing through together travel turn type
table talk teacher technology ten thank thanks those three Thursday title
tomorrow top total town training tree try Tuesday target temperature texture
theme track traditional transparent true tutorial twenty transition translation
up use us user under understand until update upload usually unit unique
university upper using useful ultra uniform URL
very video view voice version visual value virtual visit vehicle vertical
various vision volume village visible vibrant vector
with what we will when would work world who want way where why which
well write woman white water window word web wait walk watch website
week while whole without women working wall warm Wednesday welcome west
wide wind winter workflow wrong writing Windows wood worker weight
XML Xbox Xray
you your year yes young yesterday yellow yourself
zero zoom zone zip
""".split()


class EnglishLexicon:
    def __init__(self, db):
        self.db = db
        self.groups = defaultdict(dict)
        self.hits = {}
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS english_choices(word TEXT PRIMARY KEY, hits INTEGER)")
        self.hits.update(db.execute("SELECT word,hits FROM english_choices"))
        for word in WORDS:
            self.add(word)
        for word, in db.execute("SELECT DISTINCT word FROM custom_words WHERE word GLOB '[a-zA-Z]*'"):
            self.add(word, custom=True)

    def add(self, word, custom=False):
        if not (2 <= len(word) <= 32 and word.isascii() and word.isalpha()):
            return
        key = word.lower()
        bucket = self.groups[key[0]]
        if custom or key not in bucket:
            bucket[key] = (word, -1 if custom else len(bucket))

    def suggest(self, prefix):
        key = prefix.lower()
        if not key:
            return []
        bucket = self.groups.get(key[0], {})
        matches = [k for k in bucket if k.startswith(key) and k != key]
        matches.sort(key=lambda k: (-self.hits.get(k, 0), bucket[k][1]))
        result = []
        for k in matches[:9]:
            word = bucket[k][0]
            suffix = word[len(prefix):]
            if len(prefix) > 1 and prefix.isupper():
                suffix = suffix.upper()
            result.append(prefix + suffix)
        return result

    def learn(self, word):
        key = word.lower()
        if key and key in self.groups.get(key[0], {}):
            with self.db:
                self.db.execute("INSERT INTO english_choices VALUES(?,1) "
                                "ON CONFLICT(word) DO UPDATE SET hits=hits+1", (key,))
            self.hits[key] = self.hits.get(key, 0) + 1


class EnglishPrefix:
    """One unfinished word. The host has already inserted every letter."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.text = ""
        self.words = []

    def update(self, lexicon, text):
        self.text = text[:33]
        self.words = lexicon.suggest(self.text) if len(self.text) <= 32 else []

    def choice(self, index):
        if 0 <= index < len(self.words):
            word = self.words[index]
            return word, word[len(self.text):]
        return None
