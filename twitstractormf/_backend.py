"""Optional TLS impersonation discovery; live clients are not implemented yet."""


def known_impersonate_targets() -> set[str]:
    try:
        from curl_cffi.requests.impersonate import BrowserTypeLiteral

        return set(BrowserTypeLiteral.__args__)
    except ImportError:
        return set()
