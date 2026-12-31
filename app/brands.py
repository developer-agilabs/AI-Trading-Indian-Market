from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from app.db import get_ai_settings

# Curated portfolio of well-known Indian listed companies' flagship brands, products, franchises & subsidiaries.
# Format: SYMBOL -> list of (name, category, optional_note)
_CURATED_RAW: dict[str, list[tuple[str, str, str]]] = {
    # --- FMCG & Consumer Staples ---
    "MARICO": [
        ("Parachute Coconut Oil", "Hair & Coconut Oil", "Flagship market leader"),
        ("Saffola", "Edible Oils & Foods", "Cooking oil, oats, honey, soya chunks"),
        ("Saffola Masala Oats", "Healthy Foods", ""),
        ("Livon", "Hair Care", "Hair serums & conditioning"),
        ("Set Wet", "Male Grooming", "Hair gels & deodorants"),
        ("Beardo", "Male Grooming", "D2C subsidiary brand"),
        ("Just Herbs", "Personal Care", "Ayurvedic skincare & cosmetics"),
        ("Plix", "Nutrition & Wellness", "Plant-based nutrition D2C"),
        ("True Elements", "Healthy Foods", "Breakfast & snacks"),
        ("Mediker", "Hair Care", ""),
        ("Nihar Naturals", "Hair Oils", "Perfumed hair oil"),
    ],
    "HINDUNILVR": [
        ("Dove", "Beauty & Wellbeing", ""),
        ("Surf Excel", "Home Care", "Flagship detergent"),
        ("Rin / Wheel", "Home Care", "Fabric care"),
        ("Vim", "Home Care", "Dishwash"),
        ("Domex", "Home Care", "Surface disinfectant"),
        ("Lux", "Personal Care", "Soaps"),
        ("Lifebuoy", "Personal Care", "Hygiene soaps"),
        ("Clinic Plus", "Hair Care", "Shampoos"),
        ("Sunsilk / TRESemmé", "Hair Care", ""),
        ("Pond's", "Skincare", ""),
        ("Vaseline", "Skincare", ""),
        ("Lakmé", "Beauty & Cosmetics", ""),
        ("Brooke Bond (Red Label / Taj Mahal)", "Beverages", "Tea"),
        ("Lipton", "Beverages", "Green tea"),
        ("Bru", "Beverages", "Coffee"),
        ("Horlicks / Boost", "Nutrition", "Health food drinks"),
        ("Knorr", "Foods", "Soups & noodles"),
        ("Kissan", "Foods", "Ketchup & jams"),
        ("Kwality Wall's", "Ice Cream", ""),
        ("Minimalist", "Beauty & Wellbeing", "Skincare acquisition"),
    ],
    "ITC": [
        ("Aashirvaad", "Foods", "Atta, spices, salt, ready meals"),
        ("Sunfeast", "Foods", "Biscuits (Dark Fantasy, Marie Light)"),
        ("Bingo!", "Foods", "Snacks & chips"),
        ("YiPPee!", "Foods", "Instant noodles"),
        ("B Natural", "Beverages", "Fruit juices"),
        ("Classmate", "Stationery", "Notebooks & pens"),
        ("Savlon", "Personal Care", "Antiseptic & hygiene"),
        ("Fiama / Vivel", "Personal Care", "Soaps & body wash"),
        ("Engage", "Personal Care", "Deodorants & perfumes"),
        ("Mangaldeep", "Home Care", "Agarbatti"),
        ("Gold Flake / Classic", "Cigarettes", "Core cash-flow business"),
    ],
    "NESTLEIND": [
        ("Maggi", "Foods", "Noodles, sauces & masala-ae-magic"),
        ("Nescafé", "Beverages", "Coffee"),
        ("KitKat", "Confectionery", "Chocolate wafer"),
        ("Munch", "Confectionery", ""),
        ("Cerelac", "Infant Nutrition", ""),
        ("Lactogen / NAN", "Infant Nutrition", ""),
        ("Milkmaid", "Dairy", "Sweetened condensed milk"),
        ("Everyday", "Dairy", "Dairy whitener"),
        ("Milo", "Beverages", ""),
        ("Gerber", "Nutrition", ""),
    ],
    "BRITANNIA": [
        ("Good Day", "Biscuits", "Flagship cookies"),
        ("Marie Gold", "Biscuits", ""),
        ("Bourbon", "Biscuits", ""),
        ("Milk Bikis", "Biscuits", ""),
        ("Tiger", "Biscuits", ""),
        ("NutriChoice", "Health Biscuits", ""),
        ("Little Hearts", "Biscuits", ""),
        ("50-50", "Crackers", ""),
        ("Treat / Jim Jam", "Cream Biscuits", ""),
        ("Gobbles", "Cakes", ""),
        ("Winkin' Cow", "Dairy", "Milkshakes & dairy drinks"),
        ("Britannia Cheese", "Dairy", ""),
    ],
    "DABUR": [
        ("Dabur Chyawanprash", "Healthcare", "Immunity flagship"),
        ("Dabur Honey", "Healthcare", ""),
        ("Dabur Red Paste", "Oral Care", "Ayurvedic toothpaste"),
        ("Meswak", "Oral Care", ""),
        ("Real Fruit Power", "Beverages", "Packaged juices"),
        ("Dabur Amla", "Hair Care", "Hair oil"),
        ("Vatika", "Hair Care", "Shampoo & hair oil"),
        ("Honitus / Pudin Hara", "OTC Healthcare", ""),
        ("Odonil", "Home Care", "Air fresheners"),
        ("Odomos", "Home Care", "Mosquito repellent"),
        ("Badshah Masala", "Foods", "Spices subsidiary"),
    ],
    "COLPAL": [
        ("Colgate Strong Teeth", "Oral Care", "Flagship toothpaste"),
        ("Colgate MaxFresh", "Oral Care", ""),
        ("Colgate Visible White", "Oral Care", "Whitening range"),
        ("Colgate Active Salt / Vedshakti", "Oral Care", ""),
        ("Colgate Toothbrushes", "Oral Care", ""),
        ("Palmolive", "Personal Care", "Body wash & handwash"),
    ],
    "GODREJCP": [
        ("Goodknight", "Home Care", "Mosquito repellent leader"),
        ("HIT", "Home Care", "Insecticide sprays"),
        ("Cinthol", "Personal Care", "Soaps & deos"),
        ("Godrej No.1", "Personal Care", "Soaps"),
        ("Godrej Expert Rich Crème", "Hair Colour", ""),
        ("Aer", "Home Care", "Air care"),
        ("Ezee", "Home Care", "Liquid detergent"),
        ("Park Avenue / Kamasutra", "Personal Care", "Acquired Raymond consumer brands"),
    ],
    "TATACONSUM": [
        ("Tata Tea (Gold / Premium / Agni)", "Beverages", "Tea market leader"),
        ("Tetley", "Beverages", "Global tea brand"),
        ("Tata Salt", "Foods", "Flagship edible salt"),
        ("Tata Sampann", "Foods", "Pulses, spices & dry fruits"),
        ("Tata Coffee Grand", "Beverages", ""),
        ("Tata Starbucks", "Retail JV", "50:50 JV with Starbucks"),
        ("Himalayan / Tata Copper+", "Beverages", "Packaged water"),
        ("Soulfull", "Foods", "Millet breakfast cereals"),
        ("Ching's Secret / Smith & Jones", "Foods", "Capital Foods acquisition"),
        ("Organic India", "Wellness", "Organic teas & supplements"),
    ],
    "VBL": [
        ("Pepsi", "Beverages", "PepsiCo India bottling partner"),
        ("Mountain Dew", "Beverages", ""),
        ("Mirinda", "Beverages", ""),
        ("7UP", "Beverages", ""),
        ("Sting", "Energy Drinks", "High-growth segment"),
        ("Slice / Tropicana", "Juices", ""),
        ("Aquafina", "Water", ""),
        ("Gatorade", "Sports Drinks", ""),
        ("Cream Bell (select)", "Dairy/Beverages", "Value-added dairy"),
    ],
    "EMAMILTD": [
        ("Navratna Oil", "Personal Care", "Cooling hair oil"),
        ("BoroPlus", "Skincare", "Antiseptic cream"),
        ("Zandu Balm", "Healthcare", "Pain relief"),
        ("Fair and Handsome", "Male Grooming", ""),
        ("Kesh King", "Hair Care", "Ayurvedic hair oil"),
        ("Dermicool", "Personal Care", "Prickly heat powder"),
    ],
    "JYOTHYLAB": [
        ("Ujala", "Fabric Care", "Fabric whitener & detergent"),
        ("Exo", "Dishwash", ""),
        ("Pril", "Dishwash", ""),
        ("Henko", "Fabric Care", "Detergent"),
        ("Margo", "Personal Care", "Neem soap"),
        ("Maxo", "Household Insecticide", ""),
    ],
    "BIKAJI": [
        ("Bikaji Bhujia", "Snacks", "Flagship ethnic snacks"),
        ("Bikaji Namkeen", "Snacks", ""),
        ("Bikaji Rasgulla & Gulab Jamun", "Sweets", "Packaged Indian sweets"),
        ("Bikaji Papad", "Foods", ""),
        ("Bikaji Frozen Foods", "Foods", "Samosas, parathas"),
    ],
    "UNITDSPR": [
        ("McDowell's No.1", "Spirits", "Whisky"),
        ("Royal Challenge", "Spirits", ""),
        ("Signature", "Spirits", ""),
        ("Antiquity", "Spirits", ""),
        ("Black Dog", "Scotch", "Prestige & above"),
        ("Johnnie Walker (India dist.)", "Scotch", "Diageo portfolio"),
        ("Smirnoff", "Vodka", ""),
        ("Godawan", "Craft Whisky", ""),
    ],
    "RADICO": [
        ("8PM Whisky", "Spirits", ""),
        ("Magic Moments Vodka", "Spirits", "Market leader vodka"),
        ("Rampur Indian Single Malt", "Luxury Spirits", ""),
        ("Jaisalmer Indian Craft Gin", "Luxury Spirits", ""),
        ("Morpheus Brandy", "Spirits", ""),
        ("Royal Ranthambore", "Luxury Spirits", ""),
    ],
    "UBL": [
        ("Kingfisher Premium", "Beer", "Market leader beer"),
        ("Kingfisher Strong", "Beer", ""),
        ("Kingfisher Ultra", "Beer", ""),
        ("Heineken (India)", "Beer", ""),
        ("Amstel", "Beer", ""),
    ],

    # --- QSR, Restaurants & Retail ---
    "WESTLIFE": [
        ("McDonald's (West & South India)", "QSR Franchise", "Exclusive master franchisee"),
        ("McCafé", "Coffee & Bakery", "In-store café format"),
        ("McDelivery", "Delivery Platform", "Direct digital delivery channel"),
        ("McSpicy / McAloo Tikki", "Menu Flagships", ""),
    ],
    "JUBLFOOD": [
        ("Domino's Pizza (India & intl.)", "QSR Franchise", "Flagship pizza chain"),
        ("Popeyes", "QSR Franchise", "Fried chicken chain in India"),
        ("Dunkin'", "QSR Franchise", "Donuts & coffee"),
        ("Hong's Kitchen", "QSR Own Brand", "Chinese QSR"),
        ("Ekdum!", "QSR Own Brand", "Biryani chain"),
    ],
    "DEVYANI": [
        ("KFC (India)", "QSR Franchise", "Largest Yum! franchisee"),
        ("Pizza Hut (India)", "QSR Franchise", ""),
        ("Costa Coffee (India)", "Café Franchise", ""),
        ("Vaango", "QSR Own Brand", "South Indian food court"),
        ("Food Street", "Food Courts", ""),
    ],
    "SAPPHIRE": [
        ("KFC (Select India & SL)", "QSR Franchise", ""),
        ("Pizza Hut (Select India & SL)", "QSR Franchise", ""),
        ("Taco Bell (Sri Lanka)", "QSR Franchise", ""),
    ],
    "RBA": [
        ("Burger King (India & Indonesia)", "QSR Franchise", "Master franchisee"),
        ("BK Café", "Coffee & Bakery", ""),
        ("Popeyes (Indonesia)", "QSR Franchise", ""),
    ],
    "TRENT": [
        ("Westside", "Fashion Retail", "Flagship department stores"),
        ("Zudio", "Value Fashion", "High-growth fast fashion"),
        ("Star Bazaar", "Grocery Retail", "Hypermarket/supermarket JV"),
        ("Utsa", "Ethnic Wear", ""),
        ("Misbu / Samoh", "Beauty & Occasionwear", ""),
        ("Zara India (JV)", "Luxury Fashion JV", "Inditex minority JV"),
    ],
    "DMART": [
        ("DMart Stores", "Hypermarket Retail", "Value-focused everyday low price"),
        ("DMart Ready", "E-Grocery", "Online & pick-up network"),
        ("DMart Premia / Homes / Minimax", "Private Labels", "Staples & home goods"),
    ],
    "TITAN": [
        ("Tanishq", "Jewellery", "Flagship gold & diamond retail"),
        ("CaratLane", "Jewellery", "Omnichannel modern jewellery"),
        ("Mia by Tanishq", "Jewellery", "Workwear jewellery"),
        ("Zoya", "Luxury Jewellery", ""),
        ("Fastrack", "Watches & Wearables", "Youth brand"),
        ("Sonata", "Watches", "Value watches"),
        ("Titan Eye+", "Eyewear", ""),
        ("Taneira", "Ethnic Wear", "Sarees & ethnic fashion"),
        ("Skinn", "Fragrances", ""),
    ],
    "KALYANKJIL": [
        ("Kalyan Jewellers", "Jewellery Retail", "Pan-India & Middle East"),
        ("Candere", "Digital Jewellery", "Online omnichannel brand"),
    ],
    "ABFRL": [
        ("Pantaloons", "Fashion Retail", ""),
        ("Louis Philippe", "Menswear", ""),
        ("Van Heusen", "Apparel", ""),
        ("Allen Solly", "Apparel", ""),
        ("Peter England", "Menswear", ""),
        ("Sabyasachi / Shantnu & Nikhil", "Luxury Ethnic", "Designer brands"),
        ("TMRW", "D2C House of Brands", ""),
    ],
    "PAGEIND": [
        ("Jockey (India)", "Innerwear & Athleisure", "Exclusive licensee"),
        ("Speedo (India)", "Swimwear", "Exclusive licensee"),
    ],
    "MANYAVAR": [
        ("Manyavar", "Ethnic Wear", "Men's celebration wear"),
        ("Mohey", "Ethnic Wear", "Women's bridal wear"),
        ("Twamev", "Luxury Ethnic", ""),
        ("Manthan", "Value Ethnic", ""),
    ],
    "BATAINDIA": [
        ("Bata", "Footwear", ""),
        ("Hush Puppies", "Footwear", "Premium comfort"),
        ("Power", "Sports Footwear", ""),
        ("North Star", "Casual Footwear", ""),
        ("Bubblegummers", "Kids Footwear", ""),
        ("Floatz", "Casual Footwear", ""),
    ],
    "METROBRAND": [
        ("Metro Shoes", "Footwear Retail", ""),
        ("Mochi", "Footwear Retail", ""),
        ("Walkway", "Value Footwear", ""),
        ("Crocs (India retail)", "Partner Brand", ""),
        ("FitFlop / Fila (India)", "Licensed Brands", ""),
    ],
    "NYKAA": [
        ("Nykaa Beauty", "E-Commerce", "Beauty & personal care platform"),
        ("Nykaa Fashion", "E-Commerce", "Curated fashion platform"),
        ("Nykaa Cosmetics / Kay Beauty", "Owned Beauty Brands", ""),
        ("Dot & Key", "Skincare", "Owned D2C skincare"),
        ("Nykaa Luxe / On Trend", "Offline Retail", ""),
    ],
    "ETERNAL": [
        ("Zomato", "Food Delivery", "Core food-tech platform"),
        ("Blinkit", "Quick Commerce", "10-minute delivery leader"),
        ("Hyperpure", "B2B Supply", "Restaurant ingredients supply"),
        ("District", "Going-Out", "Dining, movies & live events"),
    ],
    "SWIGGY": [
        ("Swiggy Food", "Food Delivery", ""),
        ("Swiggy Instamart", "Quick Commerce", ""),
        ("Swiggy Dineout", "Dining Out", ""),
        ("Swiggy Genie / Minis", "Logistics & D2C", ""),
    ],
    "NAUKRI": [
        ("Naukri.com", "Recruitment", "India's #1 job portal"),
        ("99acres.com", "Real Estate", "Property listings portal"),
        ("Jeevansathi.com", "Matrimony", ""),
        ("Shiksha.com", "Education", ""),
        ("Policybazaar / Zomato (stakes)", "Strategic Investments", ""),
    ],
    "INDHOTEL": [
        ("Taj Hotels", "Luxury Hospitality", "Flagship iconic luxury brand"),
        ("SeleQtions", "Upscale Hotels", ""),
        ("Vivanta", "Upper Upscale Hotels", ""),
        ("Ginger", "Lean-Luxe Hotels", ""),
        ("amã Stays & Trails", "Homestays & Villas", ""),
        ("Qmin", "Gourmet Delivery", ""),
    ],
    "INDIGO": [
        ("IndiGo Airlines", "Aviation", "India's largest passenger airline"),
        ("IndiGo Stretch", "Business Class", ""),
        ("IndiGo CarGo", "Air Freight", ""),
        ("BluChip", "Loyalty Program", ""),
    ],

    # --- Automobiles & EVs ---
    "MARUTI": [
        ("Swift / Dzire", "Passenger Cars", "Top-selling hatchback/sedan"),
        ("Baleno / Fronx", "NEXA Cars", ""),
        ("Brezza / Grand Vitara", "SUVs", ""),
        ("Ertiga / XL6", "MPVs", ""),
        ("WagonR / Alto K10", "Entry Cars", ""),
        ("e Vitara", "Electric SUV", ""),
    ],
    "M&M": [
        ("Scorpio-N / Scorpio Classic", "SUVs", "Flagship SUV franchise"),
        ("XUV700 / XUV 3XO", "SUVs", ""),
        ("Thar / Thar Roxx", "Lifestyle SUVs", ""),
        ("Bolero", "Utility Vehicles", "Rural India leader"),
        ("BE 6 / XEV 9e", "Electric SUVs", ""),
        ("Mahindra Tractors / Swaraj", "Farm Equipment", "World's largest by volume"),
    ],
    "EICHERMOT": [
        ("Royal Enfield Classic 350", "Motorcycles", "Mid-size bike leader"),
        ("Royal Enfield Hunter 350 / Bullet", "Motorcycles", ""),
        ("Royal Enfield Himalayan 450", "Adventure Bikes", ""),
        ("Royal Enfield Interceptor / Continental GT", "650 Twins", ""),
        ("VE Commercial Vehicles (Eicher)", "Commercial Vehicles", "Volvo JV"),
    ],
    "BAJAJ-AUTO": [
        ("Pulsar", "Motorcycles", "Flagship sports commuter"),
        ("Chetak EV", "Electric Scooters", ""),
        ("Dominar / Avenger", "Motorcycles", ""),
        ("KTM / Triumph (India partner)", "Premium Bikes", ""),
        ("Bajaj RE / Maxima", "Three-Wheelers", "Global leader"),
    ],
    "TVSMOTOR": [
        ("TVS Apache", "Motorcycles", "Performance bikes"),
        ("TVS Jupiter", "Scooters", ""),
        ("TVS iQube", "Electric Scooters", ""),
        ("TVS NTorq", "Scooters", ""),
        ("TVS Raider", "Motorcycles", ""),
        ("Norton Motorcycles", "Luxury Bikes", "UK subsidiary"),
    ],
    "HEROMOTOCO": [
        ("Splendor+", "Motorcycles", "World's top-selling motorcycle"),
        ("HF Deluxe / Glamour", "Motorcycles", ""),
        ("Xtreme / Xpulse", "Premium Bikes", ""),
        ("Vida EV", "Electric Scooters", ""),
        ("Harley-Davidson X440 (partner)", "Premium Bikes", ""),
    ],

    # --- Paints, Adhesives, Cables & Durables ---
    "ASIANPAINT": [
        ("Royale", "Decorative Paints", "Luxury interior emulsions"),
        ("Apex Ultima", "Exterior Paints", ""),
        ("Tractor Emulsion", "Economy Paints", ""),
        ("Apcolite", "Enamels & Paints", ""),
        ("SmartCare", "Waterproofing", ""),
        ("Sleek Kitchens / Beautiful Homes", "Home Décor", ""),
    ],
    "BERGEPAINT": [
        ("Silk Glamor / Easy Clean", "Interior Paints", ""),
        ("WeatherCoat", "Exterior Paints", ""),
        ("Lewis Berger", "Premium Paints", ""),
        ("Homeshield", "Waterproofing", ""),
    ],
    "PIDILITIND": [
        ("Fevicol", "Adhesives", "Iconic near-monopoly brand"),
        ("Fevikwik", "Instant Adhesives", ""),
        ("Dr. Fixit", "Waterproofing", "Construction chemicals leader"),
        ("M-Seal", "Sealants", ""),
        ("Fevicryl", "Art & Craft", ""),
        ("Roff", "Tile Adhesives", ""),
        ("Araldite (India)", "Industrial Adhesives", ""),
    ],
    "POLYCAB": [
        ("Polycab Wires & Cables", "Cables & Wires", "Market leader in India"),
        ("Polycab Green Wires", "Building Wires", ""),
        ("Polycab Fans / Lighting / Switches", "FMEG", "Fast-moving electrical goods"),
        ("Polycab Water Heaters", "Appliances", ""),
    ],
    "HAVELLS": [
        ("Havells Wires, Switchgear & Fans", "Electricals", ""),
        ("Lloyd", "Consumer Durables", "ACs, TVs, washing machines, fridges"),
        ("Crabtree", "Switches & Home Automation", ""),
        ("Standard Electricals", "Industrial Switchgear", ""),
        ("Reo", "Economy Switches & Wires", ""),
    ],
    "VOLTAS": [
        ("Voltas Air Conditioners", "Cooling Appliances", "Market leader room AC"),
        ("Voltas Beko", "Home Appliances JV", "Fridges, washers, microwaves"),
        ("Voltas Commercial Refrigeration", "Cooling", ""),
    ],
    "BLUESTARCO": [
        ("Blue Star Room ACs", "Cooling Appliances", ""),
        ("Blue Star Commercial HVAC / Chillers", "Engineering", ""),
        ("Blue Star Deep Freezers / Water Purifiers", "Commercial & Home", ""),
    ],
    "CROMPTON": [
        ("Crompton Fans / Pumps / Lighting", "Electricals", ""),
        ("Butterfly Gandhimathi", "Kitchen Appliances", "Mixer grinders, cookers"),
    ],
    "ASTRAL": [
        ("Astral Pipes (CPVC / PVC)", "Plumbing Pipes", "Market leader"),
        ("Bondtite / Resinova", "Adhesives", ""),
        ("Gem Paints", "Paints", ""),
        ("Astral Bathware", "Sanitaryware", ""),
    ],
    "SUPREMEIND": [
        ("Supreme Pipes & Fittings", "Plastic Piping", "India's largest plastics processor"),
        ("Supreme Molded Furniture", "Consumer Products", ""),
        ("Supreme Industrial Crates & Packaging", "Industrial Products", ""),
    ],
    "DIXON": [
        ("EMS: Smartphones (Samsung, Motorola, Xiaomi, etc.)", "Contract Mfg", "OEM/ODM partner"),
        ("EMS: LED TVs, Washers, Lighting & Wearables", "Contract Mfg", ""),
    ],

    # --- Conglomerates, Telecom, Tech & Financials ---
    "RELIANCE": [
        ("Jio (Telecom / JioFiber / JioAirFiber)", "Digital Services", "India's largest telecom"),
        ("JioCinema / JioHotstar (JV)", "Media & Streaming", ""),
        ("Reliance Retail (Smart / Trends / Digital)", "Retail", "India's largest retailer"),
        ("Reliance Digital", "Electronics Retail", ""),
        ("Tira", "Beauty Retail", ""),
        ("Campa Cola", "FMCG Beverages", ""),
        ("Independence", "FMCG Staples", ""),
        ("Jamnagar Refinery / O2C", "Energy & Petrochemicals", ""),
    ],
    "BHARTIARTL": [
        ("Airtel Mobile (4G/5G)", "Telecom", ""),
        ("Airtel Xstream Fiber", "Broadband", ""),
        ("Airtel DTH", "Digital TV", ""),
        ("Airtel Payments Bank", "Fintech", ""),
        ("Airtel Business / Nxtra Data Centers", "Enterprise", ""),
        ("Wynk / Airtel Thanks", "Digital Apps", ""),
    ],
    "TCS": [
        ("TCS BaNCS", "Banking Software", "Core banking & capital markets"),
        ("TCS ADD", "Life Sciences", "Drug development platform"),
        ("TCS iON", "Education & Exams", "Assessment platform"),
        ("ignio", "AIOps Platform", "Digitate autonomous enterprise"),
        ("TCS Optumera / Quartz", "Retail & Blockchain", ""),
    ],
    "INFY": [
        ("Finacle", "Banking Software", "Global core banking platform"),
        ("Infosys Topaz", "Generative AI", "AI-first enterprise suite"),
        ("Infosys Cobalt", "Cloud Services", ""),
        ("Infosys Equinox", "Digital Commerce", ""),
        ("Infosys Springboard", "Learning Platform", ""),
    ],
    "HCLTECH": [
        ("HCLSoftware (Notes, BigFix, Commerce, Unica)", "Enterprise Software", ""),
        ("DRYiCE", "AIOps & Automation", ""),
        ("HCLTech AI Force", "Generative AI", ""),
    ],
    "BAJFINANCE": [
        ("Bajaj Finserv App & EMI Network Card", "Consumer Lending", "No-cost EMI leader"),
        ("Consumer Durables / Lifestyle Financing", "Lending", ""),
        ("Personal, SME & Gold Loans", "Lending", ""),
        ("Bajaj Fixed Deposits", "Deposits", ""),
    ],
    "HDFCBANK": [
        ("HDFC Retail Banking & Savings", "Banking", "India's largest private bank"),
        ("PayZapp / SmartBuy", "Digital Payments", ""),
        ("Infinia / Regalia / Millennia Cards", "Credit Cards", "Card market leader"),
        ("HDFC Home Loans", "Mortgages", "Post-HDFC Ltd merger"),
    ],
    "ICICIBANK": [
        ("iMobile Pay", "Digital Banking", ""),
        ("ICICI Coral / Amazon Pay ICICI Card", "Credit Cards", ""),
        ("ICICI Home / Auto / Business Loans", "Lending", ""),
    ],
    "SBIN": [
        ("YONO SBI", "Digital Banking", "Flagship super-app"),
        ("SBI Home & Retail Loans", "Banking", "India's largest bank"),
    ],
    "KOTAKBANK": [
        ("Kotak 811", "Digital Banking", "Zero-balance digital account"),
        ("Kotak Mahindra Retail & Wealth", "Banking", ""),
    ],

    # --- Pharma & Healthcare ---
    "SUNPHARMA": [
        ("Ilumya / Winlevi / Cequa", "Specialty Pharma", "US specialty dermatology/ophth"),
        ("Revital H", "Consumer Healthcare", ""),
        ("Volini", "Pain Relief", "OTC spray & gel"),
        ("Pantocid / Rosuvas / Istamet", "India Rx Brands", "Domestic leader"),
    ],
    "CIPLA": [
        ("Asthalin / Foracort / Budecort", "Respiratory", "Inhaler market leader"),
        ("Nicotex", "OTC Healthcare", "Smoking cessation"),
        ("Omnigel", "Pain Relief", ""),
        ("Cofsils", "OTC Healthcare", ""),
        ("Prolyte", "ORS / Hydration", ""),
    ],
    "DRREDDY": [
        ("Omez / Nise / Stamlo", "India Rx Brands", ""),
        ("Mintop / Atarax", "Dermatology", ""),
        ("Rebalanz / Celevida", "Nutrition", ""),
        ("Generic Injectables & Biosimilars", "Global Pharma", ""),
    ],
    "MANKIND": [
        ("Manforce", "Consumer Healthcare", "Market leader condoms"),
        ("Prega News", "Diagnostics OTC", "Pregnancy test kit"),
        ("Gas-O-Fast", "OTC Antacid", ""),
        ("HealthOK", "Multivitamins", ""),
        ("AcneStar", "Skincare", ""),
        ("Unwanted-72", "OTC Healthcare", ""),
    ],
    "APOLLOHOSP": [
        ("Apollo Hospitals", "Healthcare", "Multi-specialty hospital chain"),
        ("Apollo Pharmacy", "Retail Pharmacy", "India's largest pharmacy chain"),
        ("Apollo 24|7", "Digital Health", "Telehealth & e-pharmacy"),
        ("Apollo Diagnostics", "Diagnostics", ""),
    ],

    # --- Industrials, Infra & Defence ---
    "LT": [
        ("L&T EPC (Infra, Energy, Hi-Tech Mfg)", "Engineering", "Flagship infrastructure"),
        ("L&T Finance / LTIMindtree / LTTS", "Listed Subsidiaries", ""),
        ("L&T Defence & Aerospace", "Defence", ""),
        ("L&T Realty", "Real Estate", ""),
    ],
    "HAL": [
        ("LCA Tejas", "Fighter Aircraft", ""),
        ("LCH Prachand / ALH Dhruv", "Helicopters", ""),
        ("HTT-40 Trainer", "Aircraft", ""),
    ],
    "BEL": [
        ("Defence Radars & Electronic Warfare", "Defence Electronics", ""),
        ("Akash / Missile Systems Electronics", "Defence", ""),
        ("EVMs & VVPATs", "Civic Electronics", ""),
    ],
    "ADANIPORTS": [
        ("Mundra Port", "Ports", "India's largest commercial port"),
        ("Krishnapatnam / Dhamra / Gangavaram Ports", "Ports", ""),
        ("Adani Logistics", "Logistics & Rail", ""),
    ],
}

# Build normalized dict for fast lookup (flagship hand-curated + full 500-stock JSON catalog)
CURATED_BRANDS: dict[str, list[dict[str, str]]] = {
    sym: [{"name": n, "category": cat, "note": note, "source": "Curated"} for n, cat, note in items]
    for sym, items in _CURATED_RAW.items()
}

_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "products_catalog.json"
if _CATALOG_PATH.exists():
    try:
        _ext_catalog = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
        if isinstance(_ext_catalog, dict):
            for _sym, _items in _ext_catalog.items():
                _key = str(_sym).strip().upper()
                if _key in CURATED_BRANDS or not isinstance(_items, list):
                    continue
                _norm = [
                    {
                        "name": str(it["name"]).strip(),
                        "category": str(it.get("category") or "Portfolio").strip(),
                        "note": str(it.get("note") or "").strip(),
                        "source": "Curated",
                    }
                    for it in _items
                    if isinstance(it, dict) and str(it.get("name") or "").strip()
                ]
                if _norm:
                    CURATED_BRANDS[_key] = _norm
    except Exception:
        pass


def get_curated_brand_names_map() -> dict[str, list[str]]:
    """Return SYMBOL -> list of brand/product names (used by search_index for instant brand search)."""
    return {sym: [item["name"] for item in items] for sym, items in CURATED_BRANDS.items()}


_SPLIT_RE = re.compile(r",|\band\b|;|•", flags=re.I)
_STOP_WORDS = {
    "etc", "others", "more", "products", "services", "brands", "brand", "name", "names",
    "range", "line", "portfolio", "various", "including", "under", "its", "the", "india",
    "indian", "well", "as", "well as", "such as", "company", "limited", "inc", "corp",
}


def extract_brands_from_summary(summary: str | None, max_items: int = 14) -> list[dict[str, str]]:
    """
    Conservatively extract explicitly mentioned brands or product lines from yfinance longBusinessSummary.
    """
    if not summary:
        return []

    found: list[str] = []
    seen: set[str] = set()

    def add_phrase(raw: str) -> None:
        p = re.sub(r"\s+", " ", raw.strip(" .:;()\"'"))
        p = re.sub(r"^(?:the|its|their|our|such as|including|like|under)\s+", "", p, flags=re.I).strip()
        if not p or len(p) < 2 or len(p) > 48:
            return
        pl = p.lower()
        if pl in _STOP_WORDS or pl.startswith(("which ", "that ", "through ", "across ", "in ")):
            return
        if len(p.split()) > 5:
            return
        if pl not in seen:
            seen.add(pl)
            found.append(p)

    # Pattern 1: "under the X, Y, and Z brand(s)"
    for m in re.finditer(r"under(?:\s+the)?\s+([^.]{3,180}?)\s+brands?\b", summary, flags=re.I):
        for part in _SPLIT_RE.split(m.group(1)):
            add_phrase(part)

    # Pattern 2: "brands include X, Y, and Z."
    for m in re.finditer(r"(?:flagship\s+)?brands?\s+(?:include|are|comprise)\s+([^.]{3,180})\.", summary, flags=re.I):
        for part in _SPLIT_RE.split(m.group(1)):
            add_phrase(part)

    # Pattern 3: Conservative fallback — only match explicit product/service noun lists without audience/recipient clauses
    if len(found) < 4:
        for m in re.finditer(r"(?:manufactures|sells|markets|distributes)\s+([^.]{6,160})\.", summary, flags=re.I):
            chunk = m.group(1)
            if any(bad in chunk.lower() for bad in (
                "through a network", "across india", "segments", "two segments", "three segments",
                "customers", "clients", "channel partners", "utilities", "original equipment",
                "in india", "internationally", "worldwide", "globally",
            )):
                continue
            for part in _SPLIT_RE.split(chunk):
                if re.search(r"\b(?:to|for|with|via|by|through|across|including)\b", part, flags=re.I):
                    continue
                add_phrase(part)
            if len(found) >= max_items:
                break

    return [
        {"name": name, "category": "Product / Line", "note": "", "source": "Profile"}
        for name in found[:max_items]
    ]


def get_stock_products(stock: dict[str, Any]) -> dict[str, Any]:
    """
    Merge Curated Indian brand catalog + User Custom products + Auto-extracted Business Profile items.
    """
    sym = (stock.get("symbol") or "").strip().upper()
    curated = list(CURATED_BRANDS.get(sym, []))

    raw_custom = stock.get("custom_products")
    if raw_custom is None:
        raw_blob = stock.get("custom_products_json") or "[]"
        try:
            raw_custom = json.loads(raw_blob) if isinstance(raw_blob, str) else raw_blob
        except Exception:
            raw_custom = []
    custom: list[dict[str, str]] = []
    if isinstance(raw_custom, list):
        for c in raw_custom:
            if isinstance(c, dict) and str(c.get("name") or "").strip():
                custom.append({
                    "name": str(c["name"]).strip(),
                    "category": str(c.get("category") or "Portfolio").strip(),
                    "note": str(c.get("note") or "").strip(),
                    "source": str(c.get("source") or "Custom").strip(),
                })

    profile_extracted = extract_brands_from_summary(stock.get("summary")) if len(curated) < 3 else []

    merged: list[dict[str, str]] = []
    seen_norm: set[str] = set()
    for item in custom + curated + profile_extracted:
        key = re.sub(r"[^a-z0-9]+", "", item["name"].lower())
        if not key or key in seen_norm:
            continue
        seen_norm.add(key)
        merged.append(item)

    return {
        "symbol": sym,
        "count": len(merged),
        "has_curated": len(curated) > 0,
        "items": merged,
    }


def build_brand_discovery_prompt(stock: dict[str, Any]) -> str:
    return f"""List the major well-known consumer brands, flagship products, subsidiaries, or franchise brands owned/operated by **{stock.get('name')} ({stock.get('symbol')})** in India.

Return ONLY a valid JSON array (no markdown commentary outside the code block), up to 15 accurate items:
```json
[
  {{"name": "Brand or Product Name", "category": "Short Category", "note": "Brief factual note"}}
]
```
Do not invent or guess brands you are not confident belong to this listed company.
"""


async def discover_brands_via_ai(stock: dict[str, Any]) -> dict[str, Any]:
    cfg = get_ai_settings()
    provider = (cfg.get("provider") or "none").lower().strip()
    prompt = build_brand_discovery_prompt(stock)

    if provider == "none":
        return {
            "mode": "prompt_only",
            "prompt": prompt,
            "message": "No AI provider configured in Settings. Copy the prompt or add brands manually below.",
        }

    content = ""
    async with httpx.AsyncClient(timeout=45.0) as client:
        if provider == "gemini":
            api_key = (cfg.get("gemini_api_key") or "").strip()
            if not api_key:
                raise ValueError("Gemini API key missing in Settings.")
            model = (cfg.get("gemini_model") or "gemini-2.5-flash").strip()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            resp = await client.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini error ({resp.status_code})")
            parts = resp.json()["candidates"][0]["content"]["parts"]
            content = "\n".join(p.get("text", "") for p in parts)
        elif provider == "openai":
            api_key = (cfg.get("openai_api_key") or "").strip()
            if not api_key:
                raise ValueError("OpenAI API key missing in Settings.")
            base_url = (cfg.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/")
            model = (cfg.get("openai_model") or "gpt-4o-mini").strip()
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.1},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"OpenAI error ({resp.status_code})")
            content = resp.json()["choices"][0]["message"]["content"]
        elif provider == "anthropic":
            api_key = (cfg.get("anthropic_api_key") or "").strip()
            if not api_key:
                raise ValueError("Anthropic API key missing in Settings.")
            model = (cfg.get("anthropic_model") or "claude-3-5-sonnet-20241022").strip()
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": model, "max_tokens": 1000, "messages": [{"role": "user", "content": prompt}]},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Anthropic error ({resp.status_code})")
            content = "\n".join(b.get("text", "") for b in resp.json().get("content", []) if b.get("type") == "text")
        elif provider == "ollama":
            base_url = (cfg.get("ollama_base_url") or "http://localhost:11434").rstrip("/")
            model = (cfg.get("ollama_model") or "llama3.1").strip()
            resp = await client.post(f"{base_url}/api/generate", json={"model": model, "prompt": prompt, "stream": False})
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama error ({resp.status_code})")
            content = resp.json().get("response", "")
        else:
            raise ValueError(f"Unsupported provider: {provider}")

    m = re.search(r"(\[[\s\S]*\])", content)
    if not m:
        raise RuntimeError("AI response did not contain a valid JSON array.")
    arr = json.loads(m.group(1))
    items: list[dict[str, str]] = []
    for entry in arr[:18]:
        if isinstance(entry, dict) and str(entry.get("name") or "").strip():
            items.append({
                "name": str(entry["name"]).strip(),
                "category": str(entry.get("category") or "Portfolio").strip(),
                "note": str(entry.get("note") or "").strip(),
                "source": "AI",
            })
    return {"mode": "discovered", "provider": provider, "items": items}
