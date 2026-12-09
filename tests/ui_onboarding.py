"""Complete the same first-run flow used by the Windows and shared-link pilots."""


def open_details(panel):
    panel.wait_for(state='attached')
    if not panel.evaluate('(details) => details.open'):
        panel.locator(':scope > summary').click()


def finish_onboarding(page, parent='', child='', *, age=None, interest=''):
    flow = page.locator('#onboarding-flow')
    flow.locator(f'button[name="onboarding-age"][value="{age or "skip"}"]').click()
    flow.locator(f'button[name="onboarding-interest"][value="{interest or "skip"}"]').click()
    if parent or child:
        flow.locator('.agora-onboarding-names summary').click()
        flow.locator('input[name="onboarding-parent"]').fill(parent)
        flow.locator('input[name="onboarding-child"]').fill(child)
    flow.get_by_role('checkbox').check()
    flow.locator('button[type="submit"]').click()
    page.locator('.agora-review-link').first.wait_for()
