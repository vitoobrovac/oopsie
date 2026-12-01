import runpy
import unittest
from pathlib import Path

parse_receipt = runpy.run_path(str(Path(__file__).with_name("parse-receipt.py")))["parse_receipt"]


def line(text, x, y, width):
    return {"text": text, "confidence": 98,
            "polygon": [[x, y], [x + width, y], [x + width, y + 20], [x, y + 20]]}


def draft(*body):
    return parse_receipt({"engine": "test", "lines": [
        line("MARKET TEST", 30, 20, 220),
        line("01.10.2026 14:25", 30, 65, 180),
        line("EUR", 360, 91, 35),
        *body,
        line("SUMME:", 25, 320, 85),
        line("3,50", 350, 323, 50),
    ]})


class ParserTest(unittest.TestCase):
    def test_subsidized_canteen_uses_paid_total_and_checks_noisy_prices(self):
        for subtotal, last_price in (("5,21", 168), ("5,25", None)):
            with self.subTest(subtotal=subtotal):
                result = parse_receipt({"lines": [
                    line("Studentski centar u Varazdiru", 45, 20, 200),
                    line("Datum: 04.12.2026", 20, 53, 105),
                    line("Artikl", 20, 88, 52),
                    line("% subv. Cij.", 135, 91, 100),
                    line("Kol. Ukupno", 253, 96, 95),
                    line("Rucak 8", 20, 126, 62),
                    line("71,24% 3,00", 135, 132, 100),
                    line("1,00 3,00", 253, 135, 95),
                    line("Sok nektar borovnica", 20, 152, 238),
                    line("50, 00% 0,53", 135, 178, 100),
                    line("1,00", 253, 184, 39),
                    line("0,53", 309, 184, 39),
                    line("Tjestenina sa mesom", 20, 200, 145),
                    line("71,24%", 135, 222, 48),
                    line("1,58", 193, 224, 40),
                    line("1,00", 253, 226, 39),
                    line("1,683", 309, 228, 39),
                    line("Ukupno:", 20, 263, 65),
                    line(subtotal, 309, 266, 39),
                    line("Iznos subvencije:", 20, 289, 140),
                    line("3,61", 309, 291, 39),
                    line("ZA PLATITI:", 20, 314, 160),
                    line("1,60 EUR", 253, 335, 95),
                    line("Preostalo subvencije: 66,95", 20, 410, 320),
                ]})
                self.assertEqual(result["store"], "Studentski centar u Varaždinu")
                self.assertEqual(result["date"], "2026-12-04")
                self.assertEqual(result["currency"], "EUR")
                self.assertEqual(result["total_minor"], 160)
                self.assertEqual(result["reconciliation"]["matches_printed_total"], last_price is not None)
                self.assertEqual([row["name"] for row in result["items"]],
                                 ["Rucak 8", "Sok nektar borovnica", "Tjestenina sa mesom"])
                self.assertEqual([row["line_total_minor"] for row in result["items"]], [300, 53, last_price])
                self.assertEqual([row["quantity"] for row in result["items"]], [1, 1, 1])
                self.assertEqual(result["adjustments"][0]["line_total_minor"], -361)

    def test_invoice_allocates_verified_tax_and_uses_issue_date(self):
        result = parse_receipt({"lines": [
            line("Example craft supply", 20, 20, 170),
            line("Datum dospijeća: 27.11.2026", 20, 65, 200),
            line("Datum i vrijeme izdavanja: 12.11.26 13:21", 20, 90, 350),
            line("Vrsta robe - usluge", 20, 150, 150),
            line("Vrijed. bez PDV", 380, 150, 100),
            line("Christmas cards", 20, 190, 110),
            line("22,02", 400, 190, 55),
            line("Shipping charge", 20, 230, 110),
            line("4,79", 400, 230, 55),
            line("Cashback", 20, 270, 110),
            line("-3,00", 400, 270, 55),
            line("Rekapitulacija PDV-a:", 290, 310, 135),
            line("PDV 25%:", 290, 350, 85),
            line("Za uplatu EUR:", 290, 390, 100),
            line("29,76 EUR", 400, 390, 80),
        ]})
        self.assertEqual(result["date"], "2026-11-12")
        self.assertEqual(result["currency"], "EUR")
        self.assertEqual(result["total_minor"], 2976)
        self.assertTrue(result["reconciliation"]["matches_printed_total"])
        self.assertEqual([item["name"] for item in result["items"]], ["Christmas cards", "Shipping charge"])
        self.assertEqual(result["adjustments"][0]["line_total_minor"], -375)

    def test_paid_subscription_saves_value_instead_of_zero_balance(self):
        result = parse_receipt({"lines": [
            line("Faktura", 25, 70, 60),
            line("Datum: 7 September 2026", 25, 105, 175),
            line("Stavka", 25, 220, 65),
            line("Microsoft 365 Basic", 25, 258, 140),
            line("16,00", 380, 255, 70),
            line("PDV (25,00%):", 250, 320, 95),
            line("4,00 EUR", 380, 320, 70),
            line("Ukupni iznos (EUR):", 250, 360, 130),
            line("20,00 EUR", 395, 361, 85),
            line("Iznos za plaćanje (EUR):", 250, 390, 142),
            line("0,00", 395, 390, 80),
        ]})
        self.assertEqual(result["store"], "Microsoft")
        self.assertEqual(result["date"], "2026-09-07")
        self.assertEqual(result["total_minor"], 2000)
        self.assertEqual([item["name"] for item in result["items"]], ["Microsoft 365 Basic"])
        self.assertEqual(result["items"][0]["spending_category"], "Subscriptions")

    def test_matches_shifted_prices_and_keeps_discount_separate(self):
        result = draft(
            line("PEARS 500G", 25, 125, 150),
            line("2", 28, 148, 10),
            line("1,00", 90, 148, 39),
            line("2,00 B", 350, 142, 52),
            line("JUICE 1L", 25, 185, 145),
            line("2,00 A", 350, 201, 50),
            line("Rabatt", 25, 235, 80),
            line("-0,50", 350, 244, 55),
        )
        self.assertEqual(result["store"], "MARKET TEST")
        self.assertEqual(result["date"], "2026-10-01")
        self.assertEqual(result["total_minor"], 350)
        self.assertTrue(result["reconciliation"]["matches_printed_total"])
        self.assertEqual([item["line_total_minor"] for item in result["items"]], [200, 200])
        self.assertEqual(result["items"][0]["package_size"], {"value": 0.5, "unit": "kg"})
        self.assertEqual(result["items"][0]["quantity"], 2)
        self.assertEqual(result["adjustments"][0]["type"], "discount")
        self.assertEqual(result["adjustments"][0]["line_total_minor"], -50)

    def test_missing_price_is_left_blank(self):
        result = draft(line("PEARS", 25, 125, 100), line("JUICE", 25, 200, 90),
                       line("2,00", 350, 201, 50))
        self.assertIsNone(result["items"][0]["line_total_minor"])
        self.assertEqual(result["items"][1]["line_total_minor"], 200)
        self.assertFalse(result["reconciliation"]["matches_printed_total"])
        self.assertTrue(any("No reliable line price" in warning for warning in result["warnings"]))

    def test_table_header_and_payment_are_not_products(self):
        result = parse_receipt({"lines": [
            line("Grocero", 30, 20, 100),
            line("Description", 30, 59, 200),
            line("$", 360, 55, 12),
            line("Wholemeal bread 700g", 30, 105, 198),
            line("2.80", 355, 98, 45),
            line("Bananas per kg", 30, 145, 130),
            line("2.68", 355, 140, 45),
            line("TOTAL (3 items)", 30, 200, 145),
            line("4.00", 355, 197, 45),
            line("EFTPOS", 30, 235, 80),
            line("4.00", 355, 232, 45),
        ]})
        self.assertEqual(result["store"], "Grocero")
        self.assertIsNone(result["date"])
        self.assertEqual(result["currency"], "$")
        self.assertEqual([item["name"] for item in result["items"]], ["Wholemeal bread 700g", "Bananas per kg"])
        self.assertEqual(result["items"][0]["package_size"], {"value": 0.7, "unit": "kg"})
        self.assertEqual(result["items"][0]["quantity"], 1)
        self.assertIsNone(result["items"][1]["quantity"])
        self.assertEqual(result["total_minor"], 400)
        self.assertEqual(result["reconciliation"]["matched_total_minor"], 548)
        self.assertFalse(result["reconciliation"]["matches_printed_total"])

    def test_online_order_pairs_currency_prefixed_prices_and_skips_summary(self):
        result = parse_receipt({"lines": [
            line("Thomann", 25, 15, 88),
            line("Dear customer,", 25, 45, 120),
            line("Items ordered", 25, 75, 100),
            line("1x Yamaha TRBX 174 OVS", 100, 110, 200),
            line("Item no. 329076", 100, 128, 100),
            line("€239.00", 420, 130, 65),
            line("2x Instrument Cable", 100, 172, 190),
            line("Item no. 591811", 100, 192, 100),
            line("€14.90", 420, 190, 65),
            line("Merchandise value", 315, 235, 110),
            line("€253.90", 420, 235, 75),
            line("Net amount", 315, 260, 85),
            line("€211.58", 420, 260, 75),
            line("Total amount", 315, 290, 110),
            line("€253.90", 420, 290, 75),
            line("Order date", 25, 365, 70),
            line("15.05.2026", 155, 365, 75),
        ]})
        self.assertEqual(result["store"], "Thomann")
        self.assertEqual(result["date"], "2026-05-15")
        self.assertEqual(result["currency"], "EUR")
        self.assertEqual(result["total_minor"], 25390)
        self.assertTrue(result["reconciliation"]["matches_printed_total"])
        self.assertEqual([item["quantity"] for item in result["items"]], [1, 2])
        self.assertEqual([item["line_total_minor"] for item in result["items"]], [23900, 1490])

    def test_delivery_uses_final_column_and_american_date_when_unambiguous(self):
        result = parse_receipt({"lines": [
            line("Anfang: 11/15/2026", 25, 30, 170),
            line("Klagenfurt McDonalds", 25, 60, 140),
            line("STK BEZEICHNUNG", 25, 125, 160),
            line("GESAMT", 330, 126, 60),
            line("1 HotChickenM5", 25, 153, 130),
            line("Hot Chicken", 45, 180, 100),
            line("7.40", 210, 181, 30),
            line("6.22 A", 330, 181, 55),
            line("Delivery TOTAL", 25, 220, 130),
            line("6.22", 340, 223, 45),
        ]})
        self.assertEqual(result["date"], "2026-11-15")
        self.assertEqual(result["store"], "McDonald’s via Foodora")
        self.assertEqual(result["total_minor"], 622)
        self.assertEqual([item["line_total_minor"] for item in result["items"]], [622])

    def test_empty_input_does_not_invent_data(self):
        result = parse_receipt({"lines": []})
        self.assertEqual(result["items"], [])
        self.assertIsNone(result["total_minor"])
        self.assertEqual(result["status"], "needs_review")
