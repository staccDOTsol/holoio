"""HOLOIO daemon wire API (transport framing only for TCP/UDP sockets)."""
from __future__ import annotations

MAGIC = b"HIO1"

CMD_ECHO = 0x01          # LM byte echo (learned)
CMD_FRAME = 0x02         # LM length-prefixed frame (learned)
CMD_TCP_SYNACK = 0x03    # raw IPv4+TCP SYN -> raw SYN-ACK (circuits)
CMD_UDP_ECHO = 0x04      # raw IPv4+UDP -> raw echoed datagram (circuits)
CMD_BT_HS = 0x05         # 40B infohash||peer_id -> 68B handshake (learned)
CMD_BT_MSG = 0x06        # type||args -> wire message (learned)
CMD_TRACKER = 0x07       # 6B peer ip4+port -> bencoded tracker dict (learned)
CMD_CTX = 0x08           # k1 v1 k2 v2 q -> in-context temporary recall (learned)
CMD_ONION = 0x09         # 32B ed25519 seed -> hostname\0pubkey||expanded (circuits)
CMD_ONION_PUB = 0x0A     # 32B pubkey -> hostname (circuits)
CMD_MEM_W = 0x0B         # 2B key || value -> previous 32B row (temporary DeltaRAM)
CMD_MEM_R = 0x0C         # 2B key -> 32B row (temporary DeltaRAM)
CMD_MEM_WP = 0x0D        # persistent DeltaRAM write (baked into checkpoint tensor)
CMD_MEM_RP = 0x0E        # persistent DeltaRAM read
CMD_HOLO_RT = 0x0F       # <=64B -> decoded bytes || float32 score (FHRR hologram)
CMD_INFO = 0x10          # runtime info bytes
CMD_XMEM_ADD = 0x11      # UTF-8 message text -> JSON ingest result (xMemory decouple/aggregate)
CMD_XMEM_QUERY = 0x12    # UTF-8 question -> JSON top-down retrieval result
CMD_XMEM_STATS = 0x13    # JSON xMemory hierarchy stats

# HOLOIO-2 compiled-lane v2 tasks (learned byte transformer, corpus v2)
CMD_DNS_Q = 0x14         # dotted domain name -> DNS QNAME wire bytes (learned)
CMD_HTTP_REQ = 0x15      # path bytes -> HTTP/1.0 GET request (learned)
CMD_HTTP_RESP = 0x16     # body bytes -> HTTP/1.0 200 OK response (learned)
CMD_BT_EXT = 0x17        # 20B peer_id -> bencoded ut_metadata extension dict (learned)

CMD_NAMES = {
    CMD_ECHO: "echo", CMD_FRAME: "frame", CMD_TCP_SYNACK: "tcp_synack",
    CMD_UDP_ECHO: "udp_echo", CMD_BT_HS: "bt_hs", CMD_BT_MSG: "bt_msg",
    CMD_TRACKER: "tracker", CMD_CTX: "ctx", CMD_ONION: "onion",
    CMD_ONION_PUB: "onion_pub", CMD_MEM_W: "mem_w", CMD_MEM_R: "mem_r",
    CMD_MEM_WP: "mem_wp", CMD_MEM_RP: "mem_rp", CMD_HOLO_RT: "holo_rt",
    CMD_INFO: "info", CMD_XMEM_ADD: "xmem_add", CMD_XMEM_QUERY: "xmem_query",
    CMD_XMEM_STATS: "xmem_stats",
    CMD_DNS_Q: "dns_q", CMD_HTTP_REQ: "http_req", CMD_HTTP_RESP: "http_resp",
    CMD_BT_EXT: "bt_ext",
}
