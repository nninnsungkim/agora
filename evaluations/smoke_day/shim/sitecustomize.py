"""Test-only shim: run Edge-only check scripts in Chrome on machines without Edge.

Loaded automatically when this folder is first on PYTHONPATH. It changes nothing else.
"""
try:
    from playwright.sync_api._generated import BrowserType as _BrowserType

    _original_launch = _BrowserType.launch

    def _launch(self, *args, **kwargs):
        if kwargs.get('channel') == 'msedge':
            kwargs['channel'] = 'chrome'
        return _original_launch(self, *args, **kwargs)

    _BrowserType.launch = _launch
except Exception:  # Playwright missing: scripts that need it will fail on their own.
    pass
