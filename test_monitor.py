import os
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import monitor as m

NOW = datetime(2026, 12, 24, 10, 4)


def card(ad_id="3601", title="SEO Hilfe gesucht", desc="Für unser Büro", posted="Heute, 10:00",
         category=298, wanted=True):
    tag = "Gesuch" if wanted else "Direkt kaufen"
    return (f'<article data-adid="{ad_id}" data-href="/s-anzeige/x/{ad_id}-{category}-99">'
            f'<span>10115 Mitte</span><span>{posted}</span><h3>{title}</h3>'
            f'<p>{desc}</p><p>50 € VB</p><p><span>{tag}</span></p></article>')


def ad_page(text="Für unser Büro", details=""):
    box = f'<div id="viewad-details">{details}</div>' if details else ""
    return f'{box}<p id="viewad-description-text">{text}</p>'


def site(listing, ad=None, ad_url=None):
    """Stands in for Kleinanzeigen: search pages show `listing`, ad pages show `ad`."""
    def get(path):
        if path.startswith("/s-anzeige/"):
            return SimpleNamespace(url=ad_url or m.SITE + path, text=ad or ad_page())
        return SimpleNamespace(url=m.SITE + path, text=listing)
    return get


def http_error(status):
    return m.requests.HTTPError(str(status), response=SimpleNamespace(status_code=status))


class ReadPage(unittest.TestCase):
    def test_reads_all_fields(self):
        ad = m.parse_page(card(posted="Gestern, 18:16"), NOW)[0]
        self.assertEqual(ad, {
            "id": "3601", "title": "SEO Hilfe gesucht", "desc": "Für unser Büro", "price": "50 € VB",
            "location": "10115 Mitte", "posted": datetime(2026, 12, 23, 18, 16), "category": 298, "wanted": True,
            "link": "https://www.kleinanzeigen.de/s-anzeige/x/3601-298-99"})

    def test_reads_full_date(self):
        self.assertEqual(m.parse_page(card(posted="10.03.2025"), NOW)[0]["posted"], datetime(2025, 3, 10))

    def test_yesterday_just_after_midnight(self):
        ad = m.parse_page(card(posted="Gestern, 23:58"), datetime(2027, 1, 1, 0, 3))[0]
        self.assertEqual(ad["posted"], datetime(2026, 12, 31, 23, 58))

    def test_paid_top_ad_has_no_time(self):
        self.assertIsNone(m.parse_page(card(posted=""), NOW)[0]["posted"])

    def test_page_without_ads_is_empty(self):
        self.assertEqual(m.parse_page("<h1>Keine Ergebnisse</h1>", NOW), [])


class Filter(unittest.TestCase):
    """Real wanted ads seen on 2026-12-24, names removed."""

    def lead(self, title, desc="", **kw):
        return m.is_lead(m.parse_page(card(title=title, desc=desc, **kw), NOW)[0], NOW)

    def test_people_looking_for_help_are_leads(self):
        for title, desc in [
            ("Webseite modernisieren und bei Google sichtbar machen", "Hallo, wer kann eine bestehende Website bei Google sichtbar machen"),
            ("SEO-EXPERTE / GOOGLE ADS GESUCHT", "Für unser Unternehmen"),
            ("Freelancer für Google Ads & WordPress-SEO gesucht", "für den Start eines regionalen Online-Portals"),
            ("Profi / Freelancer gesucht Google Ads Werbung Motorrad-Onlineshop", "Freelancer / Profi / Experte für Google Ads"),
            ("Onepage Website erstellen", "wer kann mir helfen eine Website mit Onepage.io zu erstellen??"),
            ("hey __Wer kennt sich ..  MIt SEO aus,...", 'suche einen " SEO - Freak,....'),
            ("seo optemirer backlinks einer der sich gut aus kennt", "Bitte alles melden"),
            ("suche grafiker aus berlin (der mir kleine webseite fertigt", "bitte wirklich nur grafiker aus berlin"),
            ("Suche Webagentur / Webdesigner", "Wir suchen aktuell nach Agenturen"),
            ("Suche Webmaster, Webdesigner, IT für Webprojekte", "Einfache Aufgaben, wie API, CSV Listen einbauen."),
            ("Website Designer HTML Code", "Ich suche jemanden, der Spaß daran hat, 2 Homepage zu generieren"),
            ("WORDPRESS-EXPERTE gesucht", "Benötige von Zeit zu Zeit Hilfe gegen Entgelt"),
            ("Hobbyerfahrener wordpress user gesucht", "wer stellt mir gelegentlich pdfs"),
            ("Online-Shop- & Online-Marketing-Experten gesucht!", "Ich suche eine engagierte Person aus Essen"),
        ]:
            with self.subTest(title):
                self.assertTrue(self.lead(title, desc))

    def test_everyone_else_is_dropped(self):
        for title, desc in [
            # looking for work
            ("SEO- und GEO-Spezialist mit KI sucht Minijob", ""),
            ("SEO-Spezialist sucht 100 % Remote-Job", ""),
            ("Webdesigner & Mediengestalter sucht Nebenjob", "ich bin ausgebildeter Mediengestalter"),
            ("Nebenjob im Webdesign & Online-Marketing", "auf der Suche nach einem Abend- oder Wochenendjob"),
            ("Stellengesuch – Büro | Marketing | Webseiten", "sucht neue berufliche Herausforderung!"),
            ("Programmierer / Entwickler sucht neue Aufträge im Bereich Webentwicklung (Wordpress etc)", ""),
            ("SEO Marketing Manager | Teilzeit / Vollzeit | SEO | KI", ""),
            # employers and partner seekers
            ("Werkstudent (m/w/d) Online-Marketing – SEO & Content", ""),
            ("SEO-Experte sucht Elektroniker als Geschäftspartner", ""),
            ("Co-Founder / Partner für Website-Projekte gesucht", ""),
            # offering services
            ("Website für Ihren Betrieb, ab 300€ | Webdesign", "Ich baue"),
            ("Erstellung von Banner und Flyer Designs sowie auch Websiten", ""),
            ("Büroalltag Flyer Webseiten Dokumentation", "Brauchen Sie Unterstützung im Büroalltag"),
            ("2-Zi-Wohnung Berlin gesucht – biete Website + SEO", ""),
            # shops that need something else
            ("Suche leere Kartons für Onlineshop", ""),
            ("Kleiner Lagerraum für Onlineshop gesucht", ""),
            ("BARF-Manufaktur mit Onlineshop und Website zu verkaufen", ""),
            ("Suche Winterreifen", "Museo Straße"),
        ]:
            with self.subTest(title):
                self.assertFalse(self.lead(title, desc))

    def test_side_job_category_is_dropped(self):
        self.assertFalse(self.lead("Texte schreiben & Homepage-Pflege", category=107))

    def test_offers_are_dropped(self):
        self.assertFalse(self.lead("SEO Hilfe", wanted=False))

    def test_old_ads_are_dropped(self):
        self.assertFalse(self.lead("SEO Hilfe gesucht", posted="10.03.2025"))
        self.assertFalse(self.lead("SEO Hilfe gesucht", posted="Gestern, 10:03"))
        self.assertTrue(self.lead("SEO Hilfe gesucht", posted="Gestern, 10:05"))


class FullText(unittest.TestCase):
    """Texts of real ads seen on 2026-12-28, shortened, names and links removed."""

    def test_offers_and_jobs_are_dropped(self):
        for text in [
            "Arbeitszeit Vollzeit Sie investieren in Ihre Website, aber die Anfragen bleiben aus?",
            "Ich unterstütze Unternehmen dabei, ihre digitale Präsenz auszubauen",
            "Mein berufliches Ziel: Ich suche eine Anstellung in Vollzeit.",
            "Wir suchen einen Webdesigner in Festanstellung",
            "Ich habe in Neuhausen mein eigenes Webdesign-Studio.",
            "Ich baue Websites für kleine Betriebe, zum Beispiel Cafés und Läden.",
            "Ich erstelle Ihnen eine moderne Homepage",
            "Sie bekommen vorab einen kostenlosen und unverbindlichen Entwurf Ihrer Startseite.",
            "Wir suchen aktuell nach Agenturen, welche offen für eine Kooperation sind.",
        ]:
            with self.subTest(text):
                self.assertTrue(m.unwanted(text))

    def test_people_looking_for_help_are_kept(self):
        for text in [
            "Interesse besteht auch an einer langfristigen und zuverlässigen Zusammenarbeit zu fairen "
            "Konditionen. Bei Interesse gerne eine kurze Nachricht mit Informationen zu euren Leistungen",
            "Bräuchte so 2 Stunden für Fragen und Antworten zu meiner bereits bestehenden Webseite",
            "suche ich einen zuverlässigen Freelancer (m/w/d) auf Projektbasis für die Einrichtung von "
            "Google Ads. Was wir bieten: Klare Aufgabenstellung",
            "Für unser Unternehmen suchen wir einen erfahrenen Experten oder eine Agentur im Bereich SEO",
            "Einfache Aufgaben, wie API, CSV Listen einbauen. Wordpress Webprojekte hochladen",
            # made up: wording that is close to an offer or a job
            "Ich arbeite in Vollzeit und brauche jemanden, der mir eine Website baut",
            "Ich erstelle gerade meine Website und komme nicht weiter",
            "Suche Webdesigner auf Rechnung, keine Festanstellung",
            "Sie bekommen von mir alle Texte und Bilder",
            "Wir bauen Häuser und brauchen neue Webseiten",
            "Ich gestalte Schmuck und möchte eigene Webseiten haben",
            "Wir unterstützen Unternehmen bei der Buchhaltung und suchen jemanden, der unsere Website neu macht",
            "Bitte schicken Sie mir einen unverbindlichen Entwurf und Ihren Preis",
            "Suche Webdesigner auf Rechnung, keine feste Anstellung",
            "Suche Freelancer für WordPress, nicht in Festanstellung",
        ]:
            with self.subTest(text):
                self.assertIsNone(m.unwanted(text))


class Check(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = m.open_db(os.path.join(folder.name, "seen.db"))
        self.addCleanup(self.db.close)
        self.sent = []

    def check(self, get, send=None):
        return m.check(self.db, ["/a", "/b"], get, send or self.sent.append, lambda: NOW)

    def test_midnight_during_a_check(self):
        """The time must be read after the page, or "Gestern" means the wrong day."""
        time = [datetime(2026, 12, 24, 23, 59, 58)]

        def get(path):
            time[0] = datetime(2026, 12, 25, 0, 0, 1)
            return site(card(posted="Gestern, 23:58"))(path)
        m.check(self.db, ["/a"], get, self.sent.append, lambda: time[0])
        self.assertIn("vor 2 Min.", self.sent[0])

    def test_ad_found_by_two_searches_is_sent_once(self):
        self.check(site(card()))
        self.check(site(card()))
        self.assertEqual(len(self.sent), 1)
        for part in ("SEO Hilfe gesucht", "vor 4 Min.", "Für unser Büro", "10115 Mitte", "50 € VB",
                     "3601-298-99"):
            self.assertIn(part, self.sent[0])

    def test_failed_send_is_retried_next_time(self):
        def broken(_):
            raise RuntimeError("telegram down")
        with self.assertRaises(RuntimeError):
            self.check(site(card()), broken)
        self.check(site(card()))
        self.assertEqual(len(self.sent), 1)

    def test_one_failed_search_does_not_stop_the_others(self):
        def get(path):
            if path == "/a":
                raise m.requests.ConnectionError("timeout")
            return site(card())(path)
        self.check(get)
        self.assertEqual(len(self.sent), 1)

    def test_full_text_decides(self):
        self.check(site(card(), ad_page("Ich baue Websites für kleine Betriebe")))
        self.check(site(card("3602"), ad_page("Wir wachsen", "Arbeitszeit Vollzeit")))
        self.assertEqual(self.sent, [])

    def test_deleted_ad_is_not_sent(self):
        """Kleinanzeigen redirects a missing ad to a category list."""
        self.check(site(card(), ad_url=m.SITE + "/s-sonstige/c298"))
        self.check(self.ad_fails(http_error(410), "3602"))
        self.assertEqual(self.sent, [])

    def test_unreadable_ad_page_is_sent_anyway(self):
        self.check(self.ad_fails(m.requests.ConnectionError("timeout")))
        self.check(self.ad_fails(http_error(403), "3602"))
        self.assertEqual(len(self.sent), 2)

    def ad_fails(self, error, ad_id="3601"):
        def get(path):
            if path.startswith("/s-anzeige/"):
                raise error
            return site(card(ad_id))(path)
        return get

    def test_top_ad_without_time_waits_for_its_normal_copy(self):
        self.check(site(card(posted="") + card("3602", title="Winterreifen")))
        self.assertEqual(self.sent, [])
        self.check(site(card()))
        self.assertEqual(len(self.sent), 1)

    def failure(self, get):
        with self.assertRaises(SystemExit) as error:
            self.check(get)
        return error.exception.code

    def test_blocked_or_changed_site_asks_for_a_long_pause(self):
        """Must fail loudly, not look like 'no leads'."""
        self.assertEqual(self.failure(site("<h1>Zugriff verweigert</h1>")), m.BLOCKED)
        self.assertEqual(self.failure(site(card(posted="neues Format"))), m.BLOCKED)
        self.assertEqual(self.failure(mock.Mock(side_effect=http_error(403))), m.BLOCKED)

    def test_network_trouble_is_not_a_block(self):
        self.assertNotEqual(self.failure(mock.Mock(side_effect=m.requests.Timeout("slow"))), m.BLOCKED)
        self.assertNotEqual(self.failure(mock.Mock(side_effect=http_error(502))), m.BLOCKED)


class Main(unittest.TestCase):
    def test_refuses_to_run_on_github_without_secrets(self):
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}, clear=True):
            with self.assertRaises(SystemExit) as error:
                m.main()
        self.assertIn("TELEGRAM_TOKEN", str(error.exception))

    def test_quick_mode_reads_one_page(self):
        self.assertEqual(m.pages(quick=True), [m.CONFIG["quick_page"]])
        self.assertEqual(len(m.pages(quick=False)), len(m.CONFIG["searches"]))


if __name__ == "__main__":
    unittest.main()
