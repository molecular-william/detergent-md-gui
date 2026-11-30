"""The theme control: the dashboard boots dark, the header button flips it, and the choice survives a reload.

The assertion is the attribute the sheets key on *and* the colour that follows from it: a page can carry
`data-theme="dark"` and still paint light through a sheet that restated a colour, which is exactly the failure this
file is here to catch in reverse.
"""
from playwright.sync_api import expect


def page_theme(page):
    return page.evaluate("""() => { const cs = getComputedStyle(document.body);
      return {theme: document.documentElement.dataset.theme,
              background: cs.backgroundColor, color: cs.color}; }""")


def status_colours(page):
    """A running and a completed badge, and a running dot in both sheets that style one.

    "Running" must stay teal rather than collapsing into the green "completed", and the theme must win the dot's
    background over the light sheets' blue (#2672bb in the workflow timeline, #2455b0 in the runs table).
    """
    return page.evaluate("""() => {
      const badge = document.createElement('span');
      badge.className = 'badge';
      document.body.appendChild(badge);
      const badgeColour = status => {
        badge.dataset.status = status;
        const cs = getComputedStyle(badge);
        return {background: cs.backgroundColor, color: cs.color};
      };
      const dotColour = parentClass => {
        const host = document.createElement('div');
        if (parentClass) host.className = parentClass;
        host.innerHTML = '<div class="timeline-step" data-status="running"><span class="timeline-dot"></span></div>';
        document.body.appendChild(host);
        const colour = getComputedStyle(host.querySelector('.timeline-dot')).backgroundColor;
        host.remove();
        return colour;
      };
      const result = {running: badgeColour('running'), completed: badgeColour('completed'),
                      running_dot: dotColour(''), running_row_dot: dotColour('run-table')};
      badge.remove();
      return result;
    }""")


def test_the_dashboard_boots_dark_and_the_button_returns_it_to_light(dashboard, live_page):
    page, errors = live_page
    page.goto(live_page.base_url)
    toggle = page.locator('#theme-toggle')
    expect(toggle).to_be_visible()

    # Dark is the default, stated on the root and painted by the body.
    expect(toggle).to_have_attribute('aria-pressed', 'true')
    assert page_theme(page) == {'theme': 'dark', 'background': 'rgb(11, 20, 16)',
                                'color': 'rgb(213, 232, 221)'}, page_theme(page)

    # The forest palette keeps running distinct from completed: teal against green.
    status = status_colours(page)
    assert status['running'] == {'background': 'rgb(18, 48, 46)', 'color': 'rgb(111, 217, 224)'}, status
    assert status['completed'] == {'background': 'rgb(20, 43, 31)', 'color': 'rgb(127, 211, 165)'}, status
    assert status['running_dot'] == status['running_row_dot'] == 'rgb(42, 169, 184)', status

    toggle.click()
    expect(toggle).to_have_attribute('aria-pressed', 'false')
    assert page_theme(page) == {'theme': 'light', 'background': 'rgb(243, 246, 250)',
                                'color': 'rgb(28, 41, 64)'}, page_theme(page)

    # The choice is the reader's: a reload keeps it, and the button flips back.
    page.reload()
    expect(page.locator('#theme-toggle')).to_have_attribute('aria-pressed', 'false')
    assert page_theme(page)['theme'] == 'light'
    page.locator('#theme-toggle').click()
    assert page_theme(page)['theme'] == 'dark'
    assert errors == []
