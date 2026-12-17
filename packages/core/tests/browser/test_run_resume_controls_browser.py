"""The Run view's two resume doors, told apart by the body they POST.

`Resume` continues the stage that stopped from its own checkpoint and appends to the same trajectory, so it sends
`{}`. The Restart picker restarts from a stage's inputs, so it sends `{stage}`. Both go to
`POST /api/jobs/<id>/resume`; what the server does with either body is pinned by the route's own tests, and here the
answer is routed so no run is touched.

The actions are the selected run's, in the Run view now that the Runs row keeps Open, Continue, Cancel (when allowed)
and Delete. The jobs
list and the job detail are both routed: `can_continue` is the server view's field, and this page's job is to honour it -- including
its absence, which reads as false so the page works before the view grows the field.
"""
import json
import re

from playwright.sync_api import expect

CONTINUABLE = '0000000000a1'
NO_CHECKPOINT = '0000000000a2'
UNSTATED = '0000000000a3'


def job(job_id, **overrides):
    record = {
        'id': job_id, 'label': f'Run {job_id}', 'detergent': 'DDM', 'method': 'fast_forward',
        'status': 'failed', 'stage': 'CG simulation', 'run_type': 'cg',
        'created': '2026-11-02T09:00:00+00:00', 'started_at': '2026-11-02T09:00:00+00:00',
        'layout_version': 2, 'can_cancel': False, 'can_retry': True, 'can_delete': True,
        'resume_stages': ['02_system', '03_npt'], 'stages': [], 'workflow_stages': [],
        'analyses': [], 'elapsed_seconds': 60, 'revision': 1,
    }
    return record | overrides


def serve_jobs(page, records):
    """Answer the Runs and Run view lists; `records` is read at answer time, so a later call can report a new state."""
    page.route(re.compile(r'/api/jobs\?\S*$'), lambda route: route.fulfill(
        json={'jobs': records(), 'total': len(records()), 'page': 1, 'limit': 20}))


def serve_detail(page, records):
    """Answer the Run view's own detail read for the selected run."""
    def answer(route):
        wanted = re.search(r'/api/jobs/([0-9a-f]+)$', route.request.url).group(1)
        found = [record for record in records() if record['id'] == wanted]
        route.fulfill(json=found[0] if found else {'detail': 'not found'}, status=200 if found else 404)
    page.route(re.compile(r'/api/jobs/[0-9a-f]+$'), answer)


def capture_post(page, pattern, on_answer=None):
    """Route one resume request, recording its method and JSON body, then answering it."""
    asked = []

    def record(route):
        asked.append({'method': route.request.method,
                      'body': json.loads(route.request.post_data or 'null')})
        if on_answer is not None:
            on_answer()
        route.fulfill(json={'ok': True})

    page.route(pattern, record)
    return asked


def open_run_view(page, base_url, job_id):
    """The run's actions live in the Run view; a failed run has no structure, which the panel reports and survives."""
    page.goto(f'{base_url}/detergent-validation/run-view?run={job_id}')
    expect(page.locator('#run-view-actions')).to_be_visible(timeout=15000)


def test_resume_is_offered_only_for_a_run_that_can_continue(live_page):
    """Three failed runs: one with a checkpoint to continue from, one whose stage left none, and one whose view says
    nothing at all. Only the first offers Resume; an absent `can_continue` is not permission."""
    page, errors = live_page
    records = [job(CONTINUABLE, can_continue=True), job(NO_CHECKPOINT, can_continue=False), job(UNSTATED)]
    serve_jobs(page, lambda: records)
    serve_detail(page, lambda: records)

    for job_id, offered in ((CONTINUABLE, True), (NO_CHECKPOINT, False), (UNSTATED, False)):
        open_run_view(page, live_page.base_url, job_id)
        button = page.locator('#run-view-actions button', has_text='Resume')
        if offered:
            expect(button).to_have_count(1)
        else:
            expect(button).to_have_count(0)
    assert errors == [], errors


def test_resume_posts_an_empty_body_and_refreshes_the_actions(live_page):
    """`Resume` continues in place: no stage is named, and the notice says what it does with the trajectory."""
    page, errors = live_page
    state = {'records': [job(CONTINUABLE, can_continue=True, status='failed')]}
    serve_jobs(page, lambda: state['records'])
    serve_detail(page, lambda: state['records'])

    # The answer to Resume moves the run on, so the refreshed actions show its new status.
    def resumed():
        state['records'] = [job(CONTINUABLE, can_continue=True, status='running')]

    asked = capture_post(page, re.compile(rf'/api/jobs/{CONTINUABLE}/resume$'), on_answer=resumed)
    open_run_view(page, live_page.base_url, CONTINUABLE)

    page.locator('#run-view-actions button', has_text='Resume').click()

    expect(page.locator('#notice')).to_contain_text('checkpoint')
    expect(page.locator('#notice')).to_contain_text('appends')
    expect(page.locator('#run-view-actions .badge')).to_have_text('running', timeout=15000)
    assert asked == [{'method': 'POST', 'body': {}}], f'Resume must send an empty body: {asked}'
    assert errors == [], errors


def test_restart_posts_the_stage_named_in_the_picker(live_page):
    """The picker still restarts from the chosen stage, so the body names it."""
    page, errors = live_page
    records = [job(CONTINUABLE, can_continue=True)]
    serve_jobs(page, lambda: records)
    serve_detail(page, lambda: records)
    asked = capture_post(page, re.compile(rf'/api/jobs/{CONTINUABLE}/resume$'))
    open_run_view(page, live_page.base_url, CONTINUABLE)

    page.locator('#run-view-actions .resume-stage').select_option('02_system')
    page.locator('#run-view-actions button', has_text='Restart').click()

    expect(page.locator('#notice')).to_contain_text('Run resumed')
    assert asked == [{'method': 'POST', 'body': {'stage': '02_system'}}], asked
    assert errors == [], errors


def test_delete_still_sends_delete_and_returns_to_the_ledger(live_page):
    """Delete sits beside Resume and must not have changed what Delete does; the deleted run leaves the page."""
    page, errors = live_page
    records = [job(CONTINUABLE)]
    serve_jobs(page, lambda: records)
    serve_detail(page, lambda: records)
    asked = []

    def detail_or_delete(route):
        # The same URL answers the block's detail read and the Delete; only DELETE is the action under test.
        if route.request.method == 'DELETE':
            asked.append({'method': route.request.method, 'url': route.request.url})
            route.fulfill(json={'deleted': True})
        else:
            route.fulfill(json=records[0])

    page.route(re.compile(rf'/api/jobs/{CONTINUABLE}$'), detail_or_delete)
    open_run_view(page, live_page.base_url, CONTINUABLE)
    page.once('dialog', lambda dialog: dialog.accept())

    page.locator('#run-view-actions button', has_text='Delete').click()

    page.wait_for_url(re.compile(r'/detergent-validation/runs$'), timeout=15000)
    assert asked == [{'method': 'DELETE', 'url': f'{live_page.base_url}/api/jobs/{CONTINUABLE}'}], asked
    assert errors == [], errors
