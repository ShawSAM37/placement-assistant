from datetime import datetime

from pa.eligibility import ELIGIBLE, EXPIRED, NEEDS_CHECK, NOT_ELIGIBLE, Profile, check

NOW = datetime(2026, 11, 18, 12, 0)
ME = Profile(name="T", branch_aliases=["CSE", "Computer Science"], grad_year=2027,
             cgpa=8.0, tenth_percent=85, twelfth_percent=80, current_backlogs=0)


def drive(**kw):
    base = dict(min_cgpa=None, min_10th=None, min_12th=None, branches=None,
                max_current_backlogs=None, grad_year=None, deadline=None, other_conditions=None)
    base.update(kw)
    return base


def verdict(**kw):
    return check(drive(**kw), ME, NOW)[0]


def test_all_pass():
    assert verdict(min_cgpa=7.5, min_10th=70, branches=["CSE", "IT"], max_current_backlogs=0,
                   grad_year=2027, deadline="2026-11-28 17:00") == ELIGIBLE


def test_cgpa_fail():
    assert verdict(min_cgpa=8.5) == NOT_ELIGIBLE


def test_cgpa_boundary_passes():
    assert verdict(min_cgpa=8.0) == ELIGIBLE


def test_branch_fail():
    assert verdict(min_cgpa=6, branches=["Mechanical", "Automobile"]) == NOT_ELIGIBLE


def test_branch_alias_substring():
    assert verdict(min_cgpa=6, branches=["B.Tech Computer Science and Engineering"]) == ELIGIBLE


def test_open_to_all_branches():
    assert verdict(min_cgpa=6, branches=["ALL"]) == ELIGIBLE


def test_backlog_fail():
    me = Profile(cgpa=9, current_backlogs=1)
    assert check(drive(min_cgpa=7, max_current_backlogs=0), me, NOW)[0] == NOT_ELIGIBLE


def test_batch_mismatch():
    assert verdict(min_cgpa=6, grad_year=2026) == NOT_ELIGIBLE


def test_expired():
    assert verdict(min_cgpa=6, deadline="2026-11-10 17:00") == EXPIRED


def test_expired_but_also_ineligible_is_not_eligible():
    assert verdict(min_cgpa=9, deadline="2026-11-10") == NOT_ELIGIBLE


def test_other_conditions_need_check():
    assert verdict(min_cgpa=6, other_conditions="Must clear aptitude pre-screen") == NEEDS_CHECK


def test_nothing_stated_needs_check():
    assert verdict() == NEEDS_CHECK


def test_missing_profile_value_needs_check():
    me = Profile(cgpa=8, twelfth_percent=None)
    assert check(drive(min_cgpa=7, min_12th=60), me, NOW)[0] == NEEDS_CHECK


def test_date_only_deadline_valid_all_day():
    assert verdict(min_cgpa=6, deadline="2026-11-18") == ELIGIBLE


def test_unknown_backlogs_needs_check():
    me = Profile(cgpa=9)  # backlogs not provided
    assert check(drive(min_cgpa=7, max_current_backlogs=0), me, NOW)[0] == NEEDS_CHECK


def test_other_programme_branches_do_not_match_a_btech_student():
    assert verdict(min_cgpa=6, branches=["M.Tech CSE", "M.Tech IT", "M.Tech ECE"]) == NOT_ELIGIBLE
    assert verdict(min_cgpa=6, branches=["MBA"]) == NOT_ELIGIBLE
    assert verdict(min_cgpa=6, branches=["B.Tech CSE", "M.Tech CSE"]) == ELIGIBLE
    assert verdict(min_cgpa=6, branches=["CSE", "IT"]) == ELIGIBLE
    assert verdict(min_cgpa=6, branches=["B.E. Computer Science"]) == ELIGIBLE
