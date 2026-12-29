"""Writes the sample catalogue and 60 sample orders. Everything is fictional. Phone numbers use the French range reserved for fiction.

Run: python -m shop.make_data
"""

import json
import random
from pathlib import Path

HERE = Path(__file__).parent
P = [  # id, name, category, price, stock, description, details
    ("cairn-2", "Cairn 2 tent", "Tents", 289.0, 12, "A light two person tent for three seasons.", "Weight 1.9 kg. Packed size 45 x 15 cm. Waterproof to 3000 mm. Freestanding, two doors. Not made for snow."),
    ("cairn-3", "Cairn 3 tent", "Tents", 349.0, 0, "The three person version of the Cairn, with a larger porch.", "Weight 2.5 kg. Packed size 48 x 18 cm. Waterproof to 3000 mm. Freestanding, two doors. Not made for snow."),
    ("blizzard-2", "Névé 2 winter tent", "Tents", 519.0, 4, "A four season tent for wind and snow, for two people.", "Weight 3.1 kg. Five poles. Waterproof to 5000 mm. Snow skirt. Too warm for summer."),
    ("sentier-45", "Sentier 45 backpack", "Backpacks", 149.0, 25, "A 45 litre backpack for trips of two to four days.", "Weight 1.4 kg. Adjustable back from 42 to 52 cm. Rain cover included. Fits a 3 litre water bladder."),
    ("sentier-75", "Sentier 75 backpack", "Backpacks", 199.0, 7, "A 75 litre backpack for long treks.", "Weight 2.1 kg. Adjustable back from 44 to 56 cm. Rain cover included. Recommended load up to 22 kg."),
    ("ruisseau-20", "Ruisseau 20 day pack", "Backpacks", 69.0, 40, "A 20 litre pack for day walks.", "Weight 0.6 kg. Accepted as cabin luggage by most airlines. No rain cover."),
    ("duvet-0", "Marmotte 0 sleeping bag", "Sleeping", 229.0, 9, "A down sleeping bag, comfortable down to 0 °C.", "Weight 0.95 kg. Limit temperature -6 °C. Responsible down, 700 fill power. Fits people up to 1.90 m. Machine wash at 30 °C with down soap, then tumble dry on low."),
    ("synth-5", "Hérisson 5 sleeping bag", "Sleeping", 99.0, 18, "A synthetic sleeping bag, comfortable down to 5 °C.", "Weight 1.35 kg. Limit temperature 0 °C. Keeps warm when damp. Fits people up to 1.95 m. Machine wash at 30 °C."),
    ("mat-r4", "Mousse R4 sleeping mat", "Sleeping", 119.0, 15, "An insulated inflatable mat for three seasons.", "Weight 0.52 kg. R value 4.2. Thickness 8 cm. Repair kit included."),
    ("stove-one", "Braise One stove", "Cooking", 59.0, 30, "A small gas stove for one or two people.", "Weight 85 g. Works with screw-on EN 417 cartridges. Boils one litre in 3.5 minutes. Gas is not included."),
    ("pot-set", "Popote Duo cook set", "Cooking", 45.0, 22, "Two aluminium pots with folding handles.", "Capacity 1.2 and 0.8 litres. Weight 0.34 kg. Not suitable for induction or the dishwasher."),
    ("filter-1", "Source water filter", "Water", 42.0, 0, "A squeeze filter for streams and lakes.", "Removes bacteria and parasites, not viruses. Lasts for 1000 litres. Must not freeze."),
    ("boots-gr", "GR Mid boots", "Shoes", 179.0, 16, "Waterproof walking boots for marked trails.", "Sizes 36 to 47. They fit half a size small, so choose half a size larger. Can be resoled. Not made for crampons."),
    ("lamp-300", "Luciole 300 headlamp", "Accessories", 39.0, 55, "A rechargeable headlamp.", "300 lumens. 5 hours at full power, 60 hours at low power. USB-C. Splash proof IPX4."),
]  # fmt: skip
FIRST = "Alice Bruno Chloé David Emma Farid Gaëlle Hugo Inès Jonas Karim Laura Mehdi Nina Oscar Pauline Quentin Rosa Samir Théa".split()
LAST = "Arnaud Berger Colin Dupuis Evrard Faure Garnier Hubert Imbert Joly Klein Leroy Masson Noël Olivier Perrin Quillet Renard Simon Tessier".split()
STATUS = ["processing"] * 12 + ["shipped"] * 14 + ["out for delivery"] * 6 + ["delivered"] * 20 + ["returned"] * 8


def main() -> None:
    keys = ["id", "name", "category", "price", "stock", "description", "details"]
    (HERE / "products.json").write_text(json.dumps([dict(zip(keys, p, strict=True)) for p in P], indent=1, ensure_ascii=False) + "\n")
    rng = random.Random(7)
    age = {"processing": (0, 1), "shipped": (1, 3), "out for delivery": (2, 4), "delivered": (5, 50), "returned": (20, 70)}
    plain = str.maketrans("éèëêô", "eeeeo")
    orders = []
    for i, status in enumerate(STATUS):
        first, last = FIRST[i % 20], LAST[(i * 7 + i // 20) % 20]
        items = [{"product": p[0], "name": p[1], "price": p[3], "quantity": 1} for p in rng.sample(P, rng.choice([1, 1, 2, 3]))]
        orders.append({
            "number": str(70100 + i * 13), "status": status, "customer": f"{first} {last}",
            "email": f"{first}.{last}@mail.example".lower().translate(plain), "phone": f"+336399800{i:02d}", "items": items,
            "total": round(sum(x["price"] for x in items), 2), "placed_days_ago": rng.randint(*age[status]),
            **({} if status == "processing" else {"carrier": "Colis Alpin", "tracking": f"CA{rng.randrange(10**8, 10**9)}FR"}),
        })  # fmt: skip
    (HERE / "orders.json").write_text(json.dumps(orders, indent=1, ensure_ascii=False) + "\n")
    print(len(P), "products,", len(orders), "orders")


if __name__ == "__main__":
    main()
