"""Sorter tested on REAL subjects from the VIT CDC mailbox (company names are public)."""
import pytest

from pa import sorter
from pa.sorter import IGNORE, NOTICE, PROMO, REGISTRATION, SCHEDULE, SELECTION, SHORTLIST

CDC = "cdc.placement@vitstudent.ac.in"
GROUP_CDC = "\"'No Reply CDC Info' via B.Tech. CSE Batch Group\" <batch-group@vitstudent.ac.in>"
GROUP = "\"B.Tech. CSE Batch Group\" <batch-group@vitstudent.ac.in>"


def s(subject, sender=CDC):
    return sorter.sort_mail(sender, subject, 2026, 2027)


@pytest.mark.parametrize("subject,company,category", [
    ("Zanskar Tech Pvt Ltd Dream Internship Offer - 2027 Batch Registration", "Zanskar Tech Pvt Ltd", "dream"),
    ("Bank of America (BA Continuum India Pvt. Ltd.) Super Dream Offer Registration - 2027 Batch",
     "Bank of America (BA Continuum India Pvt. Ltd.)", "super dream"),
    ("Unilever : Registration : Super Dream Internship - 2027 Batch", "Unilever", "super dream"),
    ("Hyundai Motor India Dream Core Offer Registration - 2027 Batch.", "Hyundai Motor India", "dream core"),
    ("Keka - Super Dream Internship - B.Tech - 2027 Batch", "Keka", "super dream"),
    ("Volvo Group - POD - PMIS Internship Program - 2027 Batch", "Volvo Group", None),
    ("Polycab India - Graduate Trainee (Sales) Programme 2027 | Registration links", "Polycab India", None),
    ("Capgemini Exceller: Registration Deadline: Superset portal 8th November 2026", "Capgemini Exceller", None),
    ("Metro Brands Regular offer - 2027 Batch", "Metro Brands", "regular"),
])
def test_registration(subject, company, category):
    r = s(subject)
    assert r.cls == REGISTRATION and r.needs_llm
    assert r.company == company and r.category == category


@pytest.mark.parametrize("subject", [
    "Zepto - Dream Internship - MBA - 2027 Batch !",
    "Alstom - Dream Offer - M.Tech 2027 Batch",
    "Dr. Reddys Dream Core Internship / Placement - Msc Chemistry 2027 Batch",
    "Virbac Biologicals Pvt Ltd - Dream Core Internship - Life Science 2027 Batch",
    "Accenture - Dream core Offer - MBA / BBA / Bcom - 2027 Batch",
    "Kind Attn: MSc Technology Applied students",
])
def test_other_programmes_are_ignored_without_llm(subject):
    r = s(subject)
    assert r.cls == IGNORE and not r.needs_llm


def test_mba_or_btech_is_kept():
    assert s("MGH Group - Dream Offer - MBA / B.Tech - 2027 Batch").cls == REGISTRATION


def test_other_batch_ignored():
    assert s("Congratulations!! ION Group Super Dream Internship / Offer Selection List -2026 Batch Set - 5").cls == IGNORE


@pytest.mark.parametrize("subject,company", [
    ("Congratulations !! Amazon Super Dream Internship Selection list - 2027 Batch !!", "Amazon"),
    ("Congratulations!! AMD Super Dream PPO", "AMD"),
    ("PPO : Congratulations!! Mediatek Super Dream PPO Selection List 2027 batch !!", "Mediatek"),
    ("Congratulations ! All Doors Regular Internship Selection List!!", "All Doors"),
    ("Congratulations !! Microsoft Summer Internship PPO selection list 2027 batch !!", "Microsoft"),
    ("Congratulations!! Altair Engineering India Pvt Ltd (A Siemens Company) Super dream internship selection list 2027 Batch",
     "Altair Engineering India Pvt Ltd (A Siemens Company)"),
])
def test_selection_lists(subject, company):
    r = s(subject)
    assert r.cls == SELECTION and r.company == company and not r.needs_llm


@pytest.mark.parametrize("subject,company,event,dates,time", [
    ("Alstom Online Test is scheduled on 14th Nov 2026 by 5.00 pm @ Own location", "Alstom", "test", ["2026-11-14"], "17:00"),
    ("Itron next round of selection process is scheduled on 28-10-2026 by 04.00 pm @ SJT 717 CDC office",
     "Itron", "next_round", ["2026-10-28"], "16:00"),
    ("SLB - interview is scheduled on 29-10-2026 by 9:30 am @ SJT 717", "SLB", "interview", ["2026-10-29"], "09:30"),
    ("Bank of america Pre-Placement Talk Session is scheduled on 16-11-2026 by 4 pm", "Bank of america", "ppt",
     ["2026-11-16"], "16:00"),
    ("Citi next round of selection process is scheduled on 30.10.2026", "Citi", "next_round", ["2026-10-30"], None),
    ("Capgemini online - Virtual Assessments on 13-Nov-2026.", "Capgemini", "test", ["2026-11-13"], None),
    ("Alstom Interview is scheduled on 17th Nov & 18th NOV 2026 9.00 am onwards @ Own location", "Alstom",
     "interview", ["2026-11-17", "2026-11-18"], "09:00"),
    ("Pon Pure Chemicals Physical selection process is scheduled on 19th November 2026 at Chennai Office",
     "Pon Pure Chemicals", "physical", ["2026-11-19"], None),
])
def test_schedule(subject, company, event, dates, time):
    r = s(subject)
    assert r.cls == SCHEDULE and r.company == company and r.event == event
    assert r.dates == dates and r.time == time and not r.needs_llm


def test_modifiers_and_postponed():
    r = s("Re: Report immediately : Kanini Pre-placement talk and online test is scheduled on 28th October 2026 & 29th October 2026")
    assert r.cls == SCHEDULE and r.company == "Kanini" and "re" in r.modifiers
    assert s("Visteon online Test is scheduled on 14th November 2026, 5:30 pm at their own locations - Postponed").postponed


def test_shortlist():
    assert s("Kind Attention!! LTM AI Interview Shortlisted candidates!!").cls == SHORTLIST
    assert s("ZS Associates next round shortlist - AI Engineer").cls == SHORTLIST


@pytest.mark.parametrize("subject", [
    "Airtel SYNC 2026 : Cash prizes of up to ₹3 lakh, PPI opportunities with Airtel",
    "Myntra Student Ambassador Program",
    "Last Day Tomorrow: Tekion PPIs & ₹6L Prizes",
    "TCS HackQuest Season 11 Registration Extended",
    "Deadline extended: TCS CodeVita Season 14 Registrations Open",
    "VIT X Rajasthan Royals : SupeRR Selector !!",
])
def test_promos(subject):
    assert s(subject, GROUP_CDC if "TCS" in subject or "VIT X" in subject else CDC).cls == PROMO


@pytest.mark.parametrize("subject", [
    "1.5x Eligibility for IT Services companies Selected Students",
    "Guidelines for Non - CDC internship (2027 Graduating Batch)",
    "Non - CDC internship (2027 Graduating Batch) - VTOP Process",
])
def test_notices(subject):
    assert s(subject, GROUP_CDC).cls == NOTICE


def test_capgemini_deadline_reminder_is_a_drive():
    assert s("Final Reminder:Urgent: Capgemini Exceller: Deadline: 6:00 Pm today").cls == REGISTRATION


@pytest.mark.parametrize("sender,subject", [
    (GROUP, "Congratulations to Team Foresight for Securing First Place at BYTEFORGE 2026"),
    ("onlinecourses@nptel.iitm.ac.in", "NPTEL Newsletter: November 2026"),
    ("mail@mail.adobe.com", "Reminder: Students save over 71% on Creative Cloud Pro"),
    ("vimaladevi.k@vit.ac.in", "Reminder: Submit your Mini-project report in vtop"),
])
def test_other_senders_ignored(sender, subject):
    assert s(subject, sender).cls == IGNORE


def test_neo_ids_in_body_and_spreadsheet_rows():
    body = "Neo ID\nY1A4K4M2\n*X2W6U4K0*\n[Attachment text: list.xlsx]\n1 | Z9Y8X7W6 | Name | CSE\nABCD1234 Z9Y8X7W6x"
    assert sorter.neo_ids(body) == {"Y1A4K4M2", "X2W6U4K0", "Z9Y8X7W6"}
    assert sorter.on_list(body, "Z9Y8X7W6") is True
    assert sorter.on_list(body, "Z9Z9Z9Z9") is False
    assert sorter.on_list("Please carry your ID card.", "Z9Y8X7W6") is None
