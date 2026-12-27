"""A pretend shop with sample products and simple fees. It never uses the network."""

from saarthi.domain.inventory import item_words
from saarthi.shops.base import CartPrice, Line, Product

# Carts below the limit pay the fee. Large carts get a discount.
SMALL_CART_LIMIT = 430_00
SMALL_CART_FEE = 35_00
DISCOUNT_FROM = 1000_00
DISCOUNT = 50_00
MAX_RESULTS = 10

# (name, pack size, price in paise, available packs). Some names are only similar, as in real shops.
_CATALOGUE: list[tuple[str, str, int, int]] = [
    ("Aashirvaad Chakki Atta", "5 kg", 249_00, 6),
    ("Aashirvaad Chakki Atta", "1 kg", 58_00, 9),
    ("Pillsbury Chakki Atta", "5 kg", 262_00, 4),
    ("Britannia Atta Biscuits", "200 g", 40_00, 8),
    ("Daily Good Sona Masoori Rice", "1 kg", 87_00, 10),
    ("India Gate Basmati Rice", "5 kg", 451_00, 5),
    ("Tata Sampann Toor Dal", "500 g", 98_00, 13),
    ("Tata Sampann Toor Dal", "1 kg", 183_00, 8),
    ("Tata Salt", "1 kg", 28_00, 20),
    ("Madhur Sugar", "1 kg", 65_00, 15),
    ("Tata Sampann Poha", "500 g", 48_00, 6),
    ("Fortune Mustard Oil", "1 ltr", 174_00, 6),
    ("Dhara Mustard Oil", "500 ml", 92_00, 5),
    ("Fortune Sunflower Oil", "1 ltr", 149_00, 7),
    ("Amul Taaza Toned Milk", "500 ml", 28_00, 15),
    ("Nandini Toned Milk", "1 ltr", 54_00, 5),
    ("Cadbury Dairy Milk Chocolate", "50 g", 45_00, 20),
    ("Amul Masti Curd", "400 g", 35_00, 9),
    ("Amul Salted Butter", "100 g", 58_00, 10),
    ("Amul Fresh Paneer", "200 g", 89_00, 12),
    ("Farm Fresh White Eggs", "6 pcs", 55_00, 20),
    ("Farm Fresh White Eggs", "12 pcs", 105_00, 10),
    ("Britannia White Bread", "400 g", 50_00, 8),
    ("Harvest Gold Brown Bread", "400 g", 55_00, 6),
    ("Fresh Onion", "900 g - 1 kg", 42_00, 12),
    ("Fresh Potato", "1 kg", 36_00, 12),
    ("Fresh Tomato", "500 g", 22_00, 20),
    ("Kissan Tomato Ketchup", "500 g", 99_00, 7),
    ("Fresh Coriander Leaves", "100 g", 15_00, 10),
    ("Fresh Ginger", "200 g", 24_00, 10),
    ("Fresh Garlic", "200 g", 40_00, 10),
    ("Fresh Lemon", "200 g", 25_00, 10),
    ("Fresh Green Chilli", "100 g", 12_00, 10),
    ("Banana Robusta", "4 pcs", 33_00, 12),
    ("Cauliflower", "1 pc (400 g - 600 g)", 30_00, 9),
    ("Tata Tea Gold", "250 g", 135_00, 8),
    ("Red Label Tea", "100 g", 50_00, 8),
    ("Nescafe Classic Coffee", "50 g", 160_00, 8),
    ("Bru Instant Coffee", "100 g", 210_00, 5),
    ("Clinic Plus Shampoo", "175 ml", 120_00, 7),
    ("Dove Shampoo", "340 ml", 320_00, 3),
    ("Lux Soap", "3 x 100 g", 105_00, 9),
    ("Vim Dishwash Gel", "250 ml", 55_00, 10),
    ("Vim Dishwash Gel", "750 ml", 165_00, 4),
    ("Surf Excel Detergent Powder", "1 kg", 145_00, 6),
    ("Harpic Toilet Cleaner", "500 ml", 98_00, 6),
]


class PracticeShop:
    name = "Practice shop"
    warning = "Practice shop - not real prices"

    def __init__(self) -> None:
        self._products = [
            Product(f"practice-{number}", f"practice-store-{number}", *values)
            for number, values in enumerate(_CATALOGUE, start=1)
        ]

    async def search(self, queries: list[str]) -> dict[str, list[Product]]:
        return {query: self._find(query) for query in queries}

    def _find(self, query: str) -> list[Product]:
        """Return products that share a word with the query, those with the most words first."""
        words = item_words(query)

        def count(product: Product) -> int:
            return len(words & item_words(product.name))

        found = [product for product in self._products if count(product)]
        return sorted(found, key=count, reverse=True)[:MAX_RESULTS]

    async def price_cart(self, lines: list[Line]) -> CartPrice:
        items = sum(line.price_paise for line in lines)
        fees = SMALL_CART_FEE if 0 < items < SMALL_CART_LIMIT else 0
        return CartPrice(items, fees, DISCOUNT if items >= DISCOUNT_FROM else 0)
