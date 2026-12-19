from ipaddress import IPv6Address, ip_address


def is_blocked_address(address: str, *, allow_loopback: bool = False) -> bool:
    """Apply the media egress policy to a numeric IPv4 or IPv6 address."""
    ip = ip_address(address)
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return not allow_loopback
    return (
        not ip.is_global
        or ip.is_multicast
        or (isinstance(ip, IPv6Address) and ip.is_site_local)
    )
