"""Reference India battery-electric passenger car catalog (reviewed Dec 2026).

Pack sizes are manufacturer/marketplace reference values, not guaranteed usable
capacity. The driver's editable usable-capacity field remains authoritative.
"""

VEHICLE_CATALOG = {
    "Audi": {
        "Q8 e-tron": [95, 114],
        "e-tron GT": [93],
    },
    "BMW": {
        "iX1 LWB": [66],
        "iX": [100, 111],
        "i4": [84],
        "i5 LWB": [84],
        "i7": [102],
    },
    "BYD": {
        "Atto 3": [50, 61],
        "eMax 7": [55, 72],
        "Seal": [61, 83],
        "Sealion 7": [83, 92],
    },
    "Citroen": {"eC3": [29]},
    "Denza": {"D9": [103]},
    "Honda": {"Alpha": [51]},
    "Hyundai": {"Creta Electric": [42, 51], "IONIQ 5": [73, 84]},
    "Kia": {
        "Syros EV": [42, 51],
        "Carens Clavis EV": [42, 51],
        "EV6": [77, 84],
        "EV9": [100],
    },
    "Lexus": {"RZ": [71], "ES 500e": [75]},
    "Lotus": {"Eletre": [112], "Emeya": [102]},
    "Mahindra": {
        "XUV 3XO EV": [39],
        "BE 6": [59, 79],
        "XEV 9e": [59, 79],
        "XEV 9S": [59, 79],
    },
    "Maruti Suzuki": {"e VITARA": [49, 61]},
    "Mercedes-Benz": {
        "EQA": [71],
        "EQB": [71],
        "EQE SUV": [91],
        "EQS": [108],
        "EQS SUV": [118],
        "CLA Electric": [85],
        "G 580 with EQ Technology": [117],
    },
    "MG": {"Comet EV": [17], "Windsor EV": [38, 53], "ZS EV": [50], "Cyberster": [77]},
    "MINI": {"Cooper SE": [54], "Countryman Electric": [66]},
    "Porsche": {"Taycan": [89, 105], "Macan Electric": [100]},
    "Rolls-Royce": {"Spectre": [102]},
    "Tata Motors": {
        "Tiago.ev": [19, 24],
        "Tigor.ev": [26],
        "Punch.ev": [25, 35],
        "Nexon.ev": [30, 40, 45],
        "Curvv.ev": [45, 55],
        "Harrier.ev": [65, 75],
        "Sierra.ev": [55, 65, 75],
    },
    "Tesla": {"Model 3": [60, 75], "Model Y": [60, 75]},
    "Toyota": {"Urban Cruiser Ebella": [49, 61]},
    "VinFast": {"VF 6": [59.6], "VF 7": [59.6, 70.8], "VF MPV 7": [60]},
    "Volvo": {"EX30": [69], "EC40": [79], "EX40": [79], "EX90": [111]},
    "Vayve Mobility": {"Eva": [9, 12.6]},
    "Other / not listed": {"Other / enter manually": []},
}

MODEL_OPTIONS = {
    brand: {**models, "Other / enter manually": []}
    for brand, models in VEHICLE_CATALOG.items()
    if brand != "Other / not listed"
}
MODEL_OPTIONS["Other / not listed"] = VEHICLE_CATALOG["Other / not listed"]
