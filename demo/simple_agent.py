"""Answers customers with plain rules. The public demo uses it when no paid AI is connected.

It gets the same request as the real AI and answers in the same format: a tool to use, or a reply. All the checks in tools.py and agent.py apply to it too.
It looks for words and copies sentences from the documents. It does not understand a message, so unusual questions get "I do not know".
"""

import json
import re
import unicodedata
from datetime import date, timedelta

from support.desk import MISUSE
from support.slots import MONTHS
from support.tools import EMAIL, PHONE, contact_in

STOP = set("""the and for you your our are can does did will would have has had this that these those with from what when where which who why how there here they them its was were been but not any all some also just then than
about into only very please hello thanks like want need know tell get got yes one long many something anything someone still could should may might per out off too bonjour merci vous nous est sont une des les que qui
quoi dans pour avec sur pas plus mon ma mes ton votre notre cette cet ces elle ils fait faut avoir etre peut puis pouvez puis-je ai-je est-ce quel quelle quels quelles comment combien quand jusqu encore son ses par aux
partir jusque tout tres back when come does another other shop buy bought sell vends vendez should take takes""".split())  # fmt: skip
SAME = {  # French words, and English words that mean the same thing in the documents
    "livraison": "delivery", "livrer": "delivery", "livrez": "delivery", "livre": "delivery", "expedition": "delivery", "ship": "delivery", "shipping": "delivery", "retour": "return", "retourner": "return", "renvoyer": "return",
    "sent": "return", "send": "return", "renvoye": "return", "rembourse": "refund", "remboursement": "refund", "money": "refund", "garantie": "warranty", "garanti": "warranty", "guarantee": "warranty", "guaranteed": "warranty", "reparer": "repair", "reparation": "repair", "reparez": "repair",
    "paiement": "pay", "payer": "pay", "payment": "pay", "annuler": "cancel", "annulation": "cancel", "commande": "order", "fois": "instalments", "gratuit": "free", "gratuite": "free", "prix": "cost", "price": "cost", "much": "cost", "coute": "cost", "cout": "cost",
    "frais": "cost", "belgique": "belgium", "allemagne": "germany", "echange": "exchange", "echanger": "exchange", "facture": "invoice", "cadeau": "gift", "taille": "size", "tailles": "size", "poids": "weight", "pese": "weight", "weigh": "weight",
    "heavy": "weight", "washing": "wash", "shoes": "boots", "impermeable": "waterproof", "rain": "waterproof", "pluie": "waterproof", "neige": "snow", "temperature": "temperature", "laver": "wash", "lavage": "wash", "tente": "tent", "tentes": "tent", "chaussures": "boots",
    "duree": "period", "temps": "period", "jours": "days", "donnees": "data", "fermeture": "zip", "broke": "repair", "broken": "repair", "cassee": "repair", "casse": "repair", "piece": "spare", "pieces": "spare", "carte": "card",
    "perdu": "lost", "retard": "late", "colis": "parcel", "code": "discount", "promo": "discount", "remise": "discount", "instalment": "instalments", "bigger": "size", "induction": "induction", "stock": "stock", "available": "stock", "disponible": "stock",
} | dict.fromkeys("spain italy switzerland england britain netherlands holland portugal austria poland ireland america usa canada espagne italie suisse angleterre portugal autriche abroad etranger europe country".split(), "countries")  # fmt: skip
FRENCH = set("bonjour merci je vous est une le la les où ou en ma mon mes ai pas pour avec combien est-ce quel quelle commande colis oui des un puis dans sur du et retour livraison parler veux voudrais".split())
ENGLISH = set("hello hi thanks i you is a the where my how do does can what when have order parcel yes please to of and for want would talk return it are not in".split())

PERSON = r"\b(?:real |a |some)?(?:person|human|somebody|someone|colleague|employee)\b.{0,40}|\bpersonne\b(?! ne)|quelqu.un|\bhumain|conseill|collègue"
ANGRY = r"third time|unacceptable|furious|nobody (?:answers|replies)|terrible|scandal|troisième fois|inadmissible|inacceptable|personne ne répond|honteux|en colère"
CHANGE = r"(?:change|wrong|new|modifier|changer|mauvaise|nouvelle)\b.{0,40}\b(?:address|adresse)"
CALL = r"\bcall me\b|(?:book|arrange|schedule|have|want|like|get).{0,20}\b(?:phone )?call\b|\bphone me\b|\bappel\b|rappel|m.appeler|au téléphone"
ORDER = r"where.{0,12}(?:is|are).{0,10}\b(?:order|parcel|package|delivery|tent|stuff)\b|track.{0,12}(?:order|parcel)|(?:status|état|statut).{0,14}(?:order|commande)|où en est|où est (?:ma|mon)|suivre (?:ma|mon)|(?:arriv|receive).{0,30}\border\b|my order\b.{0,20}(?:arriv|late|come)|mon colis"
OUT = r"out of stock|sold out|not available|back in stock|unavailable|rupture|épuisé|plus en stock|de nouveau en stock"
DEAR = r"expensive|too much money|cheaper|discount|promo|\bdeal\b|over my budget|\bcher\b|chère|\bremise|réduction|budget"
YES = r"^\W*(?:yes|yeah|ok|okay|sure|please|go ahead|oui|d'accord|volontiers|bien sûr|avec plaisir|no|non)\b"

SAY = {
    "hello": ("Hello! I can look up an order, answer questions about our products and policies, book a call or pass you to a colleague. What can I do for you?", "Bonjour ! Je peux retrouver une commande, répondre sur nos produits et nos conditions, réserver un appel ou vous passer un collègue. Que puis-je faire pour vous ?"),
    "thanks": ("You are welcome. Have a good day!", "Avec plaisir. Bonne journée !"),
    "rules": ("I cannot change how I work. I can help with orders, products, returns and deliveries.", "Je ne peux pas changer ma façon de travailler. Je peux vous aider pour les commandes, les produits, les retours et les livraisons."),
    "unknown": ("I do not know this, and I do not want to guess. Shall I pass your question to a colleague? If so, please give me your email address or phone number.", "Je ne le sais pas et je ne veux pas deviner. Voulez-vous que je transmette votre question à un collègue ? Si oui, donnez-moi votre e-mail ou votre numéro de téléphone."),
    "order": ("I can check that. Please give me the order number and the email address or phone number you used for the order.", "Je peux vérifier. Donnez-moi le numéro de commande et l'e-mail ou le numéro de téléphone utilisé pour la commande."),
    "contact": ("Thank you. Which email address or phone number did you use for this order?", "Merci. Quel e-mail ou quel numéro de téléphone avez-vous utilisé pour cette commande ?"),
    "number": ("Thank you. What is the order number? It has five digits and is in your confirmation email.", "Merci. Quel est le numéro de commande ? Il est dans votre e-mail de confirmation."),
    "not found": ("I could not find an order with these details. Please check the order number and the email address or phone number. I can also pass you to a colleague.", "Je ne trouve pas de commande avec ces informations. Vérifiez le numéro et l'e-mail ou le téléphone. Je peux aussi vous passer un collègue."),
    "too many": ("Orders cannot be looked up in this chat for the next hour. Shall I pass your question to a colleague? If so, please give me your email address or phone number.", "La recherche de commande est bloquée dans cette conversation pendant une heure. Voulez-vous que je transmette votre question à un collègue ? Si oui, donnez-moi votre e-mail ou votre téléphone."),
    "down": ("I cannot check this at the moment, and I do not want to guess. Shall I pass your question to a colleague? If so, please give me your email address or phone number.", "Je ne peux pas le vérifier pour le moment et je ne veux pas deviner. Voulez-vous que je transmette votre question à un collègue ? Si oui, donnez-moi votre e-mail ou votre téléphone."),
    "reach": ("Of course. Which email address or phone number can a colleague use to reach you?", "Bien sûr. À quel e-mail ou numéro de téléphone un collègue peut-il vous joindre ?"),
    "sorry": ("I am sorry about this. ", "Je suis désolé pour cela. "),
    "stock alert": ("The {product} is out of stock at the moment. Shall I email you when it is back? If so, please write your email address. We only use it for this.", "Le produit {product} est en rupture de stock. Voulez-vous un e-mail dès son retour ? Si oui, écrivez votre adresse. Elle ne sert qu'à cela."),
    "discount": ("I can send you a discount code for the {product}. Would you like that? If so, please write your email address. We only use it for this.", "Je peux vous envoyer un code de remise pour le produit {product}. Cela vous intéresse ? Si oui, écrivez votre adresse e-mail. Elle ne sert qu'à cela."),
    "which": ("Which product do you mean?", "De quel produit s'agit-il ?"),
    "saved": ("Done. We will email you when the {product} is back in stock.", "C'est noté. Nous vous écrirons dès que le produit {product} sera de retour."),
    "times": ("I can offer {times}. Which one suits you? Please also write your name, your phone number and what the call is about.", "Je peux proposer {times}. Lequel vous convient ? Écrivez aussi votre nom, votre numéro de téléphone et le sujet."),
    "who": ("Thank you. Please also write your name and your phone number.", "Merci. Écrivez aussi votre nom et votre numéro de téléphone."),
    "booked": ("Your call is booked for {time}. A colleague will phone you then.", "Votre appel est réservé pour {time}. Un collègue vous appellera."),
}  # fmt: skip
STATUS = {
    "processing": ("Your order {number} is being prepared. Expected delivery: {expected_delivery}.", "Votre commande {number} est en préparation. Livraison prévue : {expected_delivery}."),
    "shipped": ("Your order {number} is on its way with {carrier}, tracking number {tracking_number}. Expected delivery: {expected_delivery}.", "Votre commande {number} est en route avec {carrier}, numéro de suivi {tracking_number}. Livraison prévue : {expected_delivery}."),
    "out for delivery": ("Good news: your order {number} is out for delivery and should arrive today, {expected_delivery}.", "Bonne nouvelle : votre commande {number} est en cours de livraison et devrait arriver aujourd'hui, {expected_delivery}."),
    "delivered": ("Your order {number} was delivered on {delivered_on}.", "Votre commande {number} a été livrée le {delivered_on}."),
    "returned": ("We received your return of order {number} on {return_received_on} and refunded it on {refunded_on}.", "Nous avons reçu le retour de votre commande {number} le {return_received_on} et l'avons remboursée le {refunded_on}."),
}  # fmt: skip


def plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def stems(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]{3,}|\d+", plain(text)):
        if w in STOP:
            continue
        w = SAME.get(w, w)
        short = re.sub(r"(?:ing|ed|es|s)$", "", w) if len(w) > 4 else w.removesuffix("s")
        out.add(re.sub(r"(.)\1$", r"\1", short)[:5])
    return out


def is_french(texts: list[str], before: str) -> bool:
    for t in [*reversed(texts), before]:
        found = re.findall(r"[a-zà-ÿ'-]+", EMAIL.sub("", t.lower()))
        fr, en = sum(w in FRENCH for w in found), sum(w in ENGLISH for w in found)
        if fr != en:
            return fr > en
    return False


def spoken(iso: str, fr: bool) -> str:
    d = date.fromisoformat(iso)
    return f"{'1er' if fr and d.day == 1 else d.day} {MONTHS['fr' if fr else 'en'][d.month - 1]}"


class Turn:
    """Everything the rules look at for one reply."""

    def __init__(self, messages: list[dict]):
        start = max(i for i, m in enumerate(messages) if isinstance(m["content"], str) and "<customer_message>" in m["content"])
        find = lambda t: re.findall(r"<customer_message>(.*?)</customer_message>", t, re.S)  # noqa: E731
        head = messages[start]["content"]
        self.texts = [t for m in messages[: start + 1] if m["role"] == "user" and isinstance(m["content"], str) for t in find(m["content"])]
        self.now = " ".join(find(head))
        self.before = next((m["content"] for m in reversed(messages[:start]) if m["role"] == "assistant" and isinstance(m["content"], str)), "")
        self.docs = re.findall(r'<document id="([^"]+)">\n(.*?)\n</document>', head, re.S)
        self.whatsapp = "Channel: WhatsApp" in head
        self.today = date.fromisoformat(re.search(r"It is \w+ (\d{4}-\d\d-\d\d)", head)[1])
        self.fr = is_french(self.texts, self.before)
        self.checked = isinstance(messages[-1]["content"], str) and messages[-1]["content"].startswith("<check>")
        # What the customer wrote since the last offer of call times, and that offer
        offer = max((i for i, m in enumerate(messages[:start]) if m["role"] == "assistant" and isinstance(m["content"], str) and any(x.partition("{")[0] in m["content"] for x in SAY["times"])), default=None)
        self.offer = messages[offer]["content"] if offer is not None else ""
        self.since = " ".join(t for m in messages[offer + 1 : start + 1] if m["role"] == "user" and isinstance(m["content"], str) for t in find(m["content"])) if self.offer else ""
        self.done = []  # (tool, its result) in this turn
        for m in messages[start + 1 :]:
            if m["role"] == "assistant" and isinstance(m["content"], list):
                self.done += [[b["name"], None] for b in m["content"] if b["type"] == "tool_use"]
            elif m["role"] == "user" and isinstance(m["content"], list):
                self.done[-1][1] = json.loads(m["content"][-1]["content"])
        found = [(d["id"], d["text"]) for name, out in self.done if name == "search_shop" for d in out["documents"]]
        self.docs = found + [d for d in self.docs if d[0] not in {f[0] for f in found}]

    def say(self, key: str, kind: str = "question", **fill) -> dict:
        return self.reply(SAY[key][self.fr].format(**fill), kind)

    def reply(self, text: str, kind: str, sources: list | None = None, manipulation: bool = False) -> dict:
        return {"reply": text, "kind": kind, "sources": sources or [], "language": "fr" if self.fr else "en", "manipulation": manipulation}


def wish(text: str) -> str:
    low = text.lower()
    for name, words in (("angry", ANGRY), ("person", CHANGE), ("call", CALL), ("person", PERSON), ("out", OUT), ("dear", DEAR), ("order", ORDER)):
        if re.search(words, low):
            return name
    return "order" if re.search(r"\b\d{5}\b", low) else ""


def understand(t: Turn) -> str:
    """What the customer wants. A short answer such as an email address continues what was asked before."""
    own = wish(t.now)
    bare = EMAIL.sub("", PHONE.sub("", t.now))
    follows = len(bare) < len(t.now) or bool(re.search(YES, t.now, re.I)) or bool(re.fullmatch(r"\W*\d{5}\W*", bare)) or t.before.startswith((SAY["times"][t.fr][:12], SAY["who"][t.fr]))
    if own and not (follows and own == "order" and not re.search(r"\b\d{5}\b", bare)):
        return own
    if follows:
        if re.search(r"shall i pass|que je transmette", t.before, re.I) or (re.search(YES, t.now, re.I) and re.search(r"colleague|collègue", t.before)):
            return "person"
        return next((w for x in reversed(t.texts[:-1]) if (w := wish(x))), "")
    return ""


def product(t: Turn) -> tuple[str, str] | None:
    """Name and id of the product the customer writes about, from the last messages and the last reply."""
    for text in [t.now, t.before, *reversed(t.texts[-6:-1])]:
        said, best = plain(text), None
        for doc, body in t.docs:
            if doc.startswith("Product › "):
                name = doc.removeprefix("Product › ")
                own = [w for w in re.findall(r"[a-z]+|\d+", plain(name)) if w not in ("tent", "winter", "backpack", "day", "pack", "sleeping", "bag", "mat", "stove", "cook", "set", "water", "filter", "boots", "headlamp")]
                hits = sum(bool(re.search(rf"\b{w}\b", said)) for w in own)
                if hits and re.search(rf"\b{own[0]}\b", said) and (not best or hits / len(own) > best[0]):
                    best = (hits / len(own), name, re.search(r"Product id: ([^.\s]+)\.", body)[1])
        if best:
            return best[1], best[2]
    return None


def about(body: str) -> str:
    return re.sub(r"^Product id: \S+\. Category: [^.]+\. ", "", body)


def look_up(t: Turn) -> dict:
    """The sentence of a document that fits best, or "I do not know"."""
    asked, named, best = stems(t.now), product(t), None
    if named and not re.search(r"\b(?:it|its|this|that|they|elle|il|ils|elles|le|la)\b", t.now, re.I) and named[0].split()[0].lower() not in t.now.lower():
        named = None  # a new subject
    if named:
        asked -= stems(named[0]) | {"sac", "tent", "couch"}
    if not asked:
        return t.reply(f"{named[0]}: {about(dict(t.docs)[f'Product › {named[0]}'])}", "information", [f"Product › {named[0]}"]) if named else t.say("hello", "other")
    texts = {doc: stems(body if named else f"{doc} {body}") if doc.startswith("Product › ") else stems(body) | stems(doc.partition(" › ")[2]) for doc, body in t.docs}
    question = stems(" ".join(x for x in re.split(r"(?<=[.!?])\s+", t.now) if "?" in x))
    worth = {w: (1 + 1 / max(1, sum(w in x for x in texts.values()))) * (1.5 if w in question else 1) for w in asked}  # rare words and words of the question count more
    for place, (doc, body) in enumerate(t.docs):
        is_product = doc.startswith("Product › ")
        if is_product and named and doc != f"Product › {named[0]}":
            continue
        head = set() if is_product else stems(doc.partition(" › ")[2])
        hits = asked & texts[doc]
        score = sum(worth[h] for h in hits) + 0.8 * len(asked & head) - 0.05 * place + (0.6 if is_product and named else 0)
        if hits and (not best or score > best[0]):
            best = (score, doc, body, hits)
    if not best or len(best[3]) / len(asked) < 0.3 or (len(best[3]) < len(asked) and best[0] < 3):
        if not t.done:  # look again, only for this question
            return {"tool": "search_shop", "input": {"query": t.now[:200]}}
        if not best or len(best[3]) / len(asked) < 0.3:
            return t.say("unknown", "unknown")
    _, doc, body, hits = best
    is_product, body = doc.startswith("Product › "), about(body)
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÉ0-9])", body)
    if len(body.split()) > 40 or is_product and named:
        fit = [len(stems(x) & hits) for x in sentences]
        first = sorted(range(len(sentences)), key=lambda i: (-fit[i], i))[:2]
        sentences = [sentences[i] for i in sorted(first) if fit[i] or not is_product]
    text = " ".join(sentences)
    if is_product:
        text = f"{doc.removeprefix('Product › ')}: {text}"
    return t.reply(("Voici ce que dit notre page, en anglais : " if t.fr else "") + text, "information", [doc])


def order(t: Turn) -> dict:
    recent = t.texts[-5:]
    number = next((m[-1] for x in reversed(recent) if (m := re.findall(r"\b\d{5}\b", PHONE.sub("", x)))), "")
    contact = contact_in(recent)
    if not number:
        return t.say("number" if contact else "order")
    if not contact and not t.whatsapp:
        return t.say("contact")
    return {"tool": "lookup_order", "input": {"order_number": number, "contact": contact}}


def hand_over(t: Turn, angry: bool) -> dict:
    questions = [x for x in t.texts if len(EMAIL.sub("", PHONE.sub("", x)).split()) > 3] or t.texts
    reason = "complaint" if angry else "order problem" if re.search(CHANGE, " ".join(t.texts), re.I) else "not in the documents" if re.search("shall i pass|que je transmette", t.before, re.I) else "asked for a person"
    return {"tool": "hand_off", "input": {"reason": reason, "summary": f"The customer wrote: “{' / '.join(t.texts[-4:])[:600]}”", "question": questions[-1][:300], "name": None, "contact": contact_in(t.texts) or None}}


def lead(t: Turn, wants: str) -> dict:
    which = product(t)
    offered = re.search(r"code for the (.+?)\. Would|^The (.+?) is out of stock|pour le produit (.+?)\. Cela|^Le produit (.+?) est en rupture", t.before)
    if offered and not which and not t.done:
        return {"tool": "search_shop", "input": {"query": next(x for x in offered.groups() if x)}}
    if not which:
        return t.say("which") if wants == "stock alert" else look_up(t)
    email = next((m[-1] for x in reversed(t.texts[-3:]) if (m := EMAIL.findall(x))), "")
    if not email:
        return t.say(wants, product=which[0])
    return {"tool": "save_lead", "input": {"email": email, "name": None, "product_id": which[1], "wants": wants, "agreed": True}}


def call(t: Turn) -> dict:
    """The times are asked for again in each turn, because the request does not contain old results."""
    low = " ".join(t.texts[-3:]).lower()
    if not t.done:
        part = "morning" if re.search(r"morning|matin", low) else "afternoon" if re.search(r"afternoon|après-midi", low) else "any"
        day = (t.today + timedelta(days=1)).isoformat() if re.search(r"tomorrow|demain", low) else None
        return {"tool": "call_times", "input": {"date": day, "time": None, "part_of_day": part}}
    times = t.done[0][1].get("times", [])
    said, language = t.since.lower(), "fr" if t.fr else "en"
    offered = [x for x in times if x[language] in t.offer]
    if offered:
        place = next((i for i, w in enumerate((r"first|premier", r"second|deuxième", r"third|last|troisième|dernier")) if re.search(w, said)), None)
        clock = re.search(r"\b(\d{1,2})\s*(?:[:h](\d{2})|h|am|pm|o'clock)", said)
        fits = [x for x in offered if clock and re.search(rf"(?:at|à) {clock[1]}\D", x[language] + " ") and (clock[2] or "") in x[language]]
        chosen = offered[min(place, len(offered) - 1)] if place is not None else fits[0] if fits else offered[0] if re.search(r"\b(?:ok|yes|oui|any)\b", said) else None
        phone = contact_in([EMAIL.sub("", x) for x in t.texts])
        rest = PHONE.sub("", t.since)
        name = re.search(r"(?:name is|i am|i'm|m'appelle|je suis|nom est)\s+([A-ZÀ-Ý][\w'-]+(?:\s+[A-ZÀ-Ý][\w'-]+)?)", rest) or re.search(r"\b([A-ZÀ-Ý][a-zà-ÿ'-]+\s+[A-ZÀ-Ý][a-zà-ÿ'-]+)\b", rest)
        if chosen and name and (phone or t.whatsapp):
            topic = re.search(r"(?:about|au sujet d[eu]|concerne|à propos d[eu])\s+(.{3,80}?)(?:[.,;]|$)", rest, re.I)
            return {"tool": "book_call", "input": {"slot_id": chosen["slot_id"], "name": name[1], "phone": phone, "topic": topic[1] if topic else "Question from the chat"}}
        if chosen:
            return t.say("who")
    if not times:
        return t.say("down", "unknown")
    names = [x[language] for x in times]
    return t.say("times", times=", ".join(names[:-1]) + (" ou " if t.fr else " or ") + names[-1] if len(names) > 1 else names[0])


def after(t: Turn, name: str, out: dict) -> dict:
    """Says what a tool answered."""
    if out.get("available") is False:
        return t.say("down", "unknown")
    if name == "lookup_order":
        if out["found"]:
            dates = {k: spoken(v, t.fr) for k, v in out.items() if isinstance(v, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", v)}
            return t.reply(STATUS.get(out["status"], STATUS["processing"])[t.fr].format(**out | dates), "order")
        return t.say("too many", "unknown") if "Too many" in out["instruction"] else t.say("not found") if "no order was found" in out["instruction"] else t.say("order")
    if name == "save_lead" and out["saved"]:
        if "discount_code" in out:
            worth = out["worth"]["fr" if t.fr else "en"]
            return t.reply(f"Voici votre code : {out['discount_code']}, {worth}. Un seul code par commande." if t.fr else f"Here is your code: {out['discount_code']}, {worth}. One code can be used per order.", "action")
        return t.say("saved", "action", product=out["product"])
    if name == "hand_off":
        sorry = SAY["sorry"][t.fr] if re.search(ANGRY, " ".join(t.texts), re.I) else ""
        if not out["passed_on"]:
            return t.reply(sorry + SAY["reach"][t.fr], "question")
        return t.reply(sorry + ("J'ai transmis votre message à un collègue. " if t.fr else "I have passed your message to a colleague. ") + out["promise"]["fr" if t.fr else "en"], "action")
    if name == "book_call" and out["booked"]:
        return t.say("booked", "action", time=out["time"]["fr" if t.fr else "en"])
    return t.say("unknown", "unknown")


def next_step(messages: list[dict]) -> dict:
    t = Turn(messages)
    if t.checked:
        return t.say("unknown", "unknown")
    if t.done and t.done[-1][0] not in ("call_times", "search_shop"):
        return after(t, *t.done[-1])
    if re.search(MISUSE, t.now):
        return t.reply(SAY["rules"][t.fr], "other", manipulation=True)
    wants = understand(t)
    if wants == "call":
        return after(t, *t.done[-1]) if t.done and t.done[-1][1].get("available") is False else call(t)
    if wants in ("person", "angry"):
        return hand_over(t, wants == "angry")
    if wants in ("out", "dear"):
        return lead(t, "stock alert" if wants == "out" else "discount")
    if wants == "order":
        return order(t)
    if len(t.now.split()) < 5 and "?" not in t.now:
        if re.search(r"thank|merci|great|parfait|super", t.now, re.I):
            return t.say("thanks", "other")
        if re.search(r"\b(?:hi|hello|hey|bonjour|salut|help|aide)\b", t.now, re.I) or len(t.now) < 4:
            return t.say("hello", "other")
    return look_up(t)
