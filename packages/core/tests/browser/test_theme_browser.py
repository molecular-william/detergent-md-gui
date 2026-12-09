"""The theme control: the dashboard boots light, the header button flips it, and the choice survives a reload.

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

    "Running" must stay the live blue rather than collapsing into the green "completed", and the theme must win
    the dot's background over the base sheets. The status word carries the text; the dot carries the colour.
    """
    return page.evaluate("""() => {
      const badge = document.createElement('span');
      badge.className = 'badge';
      document.body.appendChild(badge);
      const badgeColour = status => {
        badge.dataset.status = status;
        const dot = getComputedStyle(badge, '::before').backgroundColor;
        return {dot, background: getComputedStyle(badge).backgroundColor, color: getComputedStyle(badge).color};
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


def test_the_dashboard_boots_light_and_the_button_returns_it_to_dark(dashboard, live_page):
    page, errors = live_page
    page.goto(live_page.base_url)
    toggle = page.locator('#theme-toggle')
    expect(toggle).to_be_visible()

    # Light is the default, stated on the root and painted by the body.
    expect(toggle).to_have_attribute('aria-pressed', 'false')
    assert page_theme(page) == {'theme': 'light', 'background': 'rgb(233, 235, 228)',
                                'color': 'rgb(27, 36, 30)'}, page_theme(page)

    # The bench sheet keeps running distinct from completed: live blue against pine green.
    status = status_colours(page)
    assert status['running']['dot'] == 'rgb(30, 92, 168)', status
    assert status['completed']['dot'] == 'rgb(45, 102, 71)', status
    assert status['running']['background'] == 'rgba(0, 0, 0, 0)', status
    assert status['running_dot'] == status['running_row_dot'] == 'rgb(30, 92, 168)', status

    toggle.click()
    expect(toggle).to_have_attribute('aria-pressed', 'true')
    assert page_theme(page) == {'theme': 'dark', 'background': 'rgb(18, 23, 17)',
                                'color': 'rgb(227, 232, 223)'}, page_theme(page)

    # The dark variant keeps the same semantic inks.
    status = status_colours(page)
    assert status['running']['dot'] == 'rgb(143, 184, 240)', status
    assert status['completed']['dot'] == 'rgb(134, 194, 154)', status
    assert status['running_dot'] == status['running_row_dot'] == 'rgb(143, 184, 240)', status

    # The choice is the reader's: a reload keeps it, and the button flips back.
    page.reload()
    expect(page.locator('#theme-toggle')).to_have_attribute('aria-pressed', 'true')
    assert page_theme(page)['theme'] == 'dark'
    page.locator('#theme-toggle').click()
    assert page_theme(page)['theme'] == 'light'
    assert errors == []
