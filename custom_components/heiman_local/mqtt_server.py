"""Minimal asyncio TLS MQTT 3.1.1 broker for Heiman WS2GW-R gateways.

The WS2GW-R firmware connects to port 1884 with MBEDTLS_SSL_VERIFY_NONE and offers:
  0x008C TLS_PSK_WITH_AES_128_CBC_SHA
  0x008D TLS_PSK_WITH_AES_256_CBC_SHA
  0x002F TLS_RSA_WITH_AES_128_CBC_SHA
  0x0039 TLS_DHE_RSA_WITH_AES_256_CBC_SHA
  0x003D TLS_RSA_WITH_AES_256_CBC_SHA256
  0x003C TLS_RSA_WITH_AES_128_CBC_SHA256

Serving TLSv1.2 with a self-signed RSA-2048 cert and AES256-SHA256 / AES128-SHA256 /
AES128-SHA negotiates cleanly with standard Python ssl + OpenSSL 3, requiring zero
external broker or PSK key files.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import ssl
import struct
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

_LOGGER = logging.getLogger(__name__)

# Ciphers matching firmware 0x000d3b2c RSA suites (OpenSSL 3 requires @SECLEVEL=0 for RSA key exchange)
HEIMAN_TLS_CIPHERS = "AES256-SHA256:AES128-SHA256:AES128-SHA:@SECLEVEL=0"


def ensure_self_signed_cert(cert_dir: str | Path) -> tuple[Path, Path]:
    """Generate and cache a self-signed RSA-2048 certificate for the local MQTT server."""
    cert_dir = Path(cert_dir)
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "heiman_local_cert.pem"
    key_path = cert_dir / "heiman_local_key.pem"

    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "spmqtt.heiman.cn"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Heiman Local"),
        ]
    )
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=3650))
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def create_server_ssl_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
    """Create a TLSv1.2 SSLContext compatible with the WS2GW-R mbedTLS client."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers(HEIMAN_TLS_CIPHERS)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx


def _encode_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


async def _read_remaining_length(reader: asyncio.StreamReader) -> int:
    multiplier = 1
    value = 0
    for _ in range(4):
        raw = await reader.readexactly(1)
        b = raw[0]
        value += (b & 0x7F) * multiplier
        if (b & 0x80) == 0:
            return value
        multiplier *= 128
    raise ValueError("Malformed MQTT remaining length")


def _read_utf8(buf: bytes, offset: int) -> tuple[str, int]:
    if offset + 2 > len(buf):
        raise ValueError("Truncated MQTT UTF-8 length")
    slen = struct.unpack_from("!H", buf, offset)[0]
    offset += 2
    if offset + slen > len(buf):
        raise ValueError("Truncated MQTT UTF-8 string")
    return buf[offset : offset + slen].decode("utf-8", errors="replace"), offset + slen


def _encode_utf8(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


class MQTTClientSession:
    """Active TCP/TLS session for one connected Heiman gateway."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        client_id: str,
        username: str | None,
        peer: str,
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.client_id = client_id
        self.username = username
        self.peer = peer
        self.subscriptions: set[str] = set()
        self._write_lock = asyncio.Lock()

    async def send_raw(self, data: bytes) -> None:
        async with self._write_lock:
            self.writer.write(data)
            await self.writer.drain()

    async def publish(self, topic: str, payload: bytes | str) -> None:
        """Send a QoS 0 PUBLISH packet to this gateway."""
        body = payload.encode("utf-8") if isinstance(payload, str) else payload
        var_hdr = _encode_utf8(topic) + body
        pkt = bytes([0x30]) + _encode_remaining_length(len(var_hdr)) + var_hdr
        await self.send_raw(pkt)

    async def close(self) -> None:
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass


ConnectCallback = Callable[[MQTTClientSession], Awaitable[None]]
DisconnectCallback = Callable[[MQTTClientSession], Awaitable[None]]
PublishCallback = Callable[[MQTTClientSession, str, bytes], Awaitable[None]]


class HeimanMQTTServer:
    """Embedded asyncio TLS MQTT 3.1.1 server dedicated to Heiman gateways."""

    def __init__(
        self,
        host: str,
        port: int,
        cert_dir: str | Path,
        on_connect: ConnectCallback | None = None,
        on_disconnect: DisconnectCallback | None = None,
        on_publish: PublishCallback | None = None,
        use_tls: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.cert_dir = Path(cert_dir)
        self.on_connect = on_connect
        self.on_disconnect = on_disconnect
        self.on_publish = on_publish
        self.use_tls = use_tls

        self._server: asyncio.Server | None = None
        self._sessions: dict[str, MQTTClientSession] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def sessions(self) -> dict[str, MQTTClientSession]:
        return self._sessions

    async def start(self) -> None:
        ssl_ctx = None
        if self.use_tls:
            def _prepare_ssl() -> ssl.SSLContext:
                cert_path, key_path = ensure_self_signed_cert(self.cert_dir)
                return create_server_ssl_context(cert_path, key_path)

            ssl_ctx = await asyncio.to_thread(_prepare_ssl)
        self._server = await asyncio.start_server(
            self._handle_connection,
            host=self.host,
            port=self.port,
            ssl=ssl_ctx,
        )
        addrs = ", ".join(str(s.getsockname()) for s in (self._server.sockets or []))
        _LOGGER.info(
            "Heiman Local MQTT server listening on %s (TLS=%s)", addrs, self.use_tls
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        for session in list(self._sessions.values()):
            await session.close()
        self._sessions.clear()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    async def publish_to_client(
        self, client_id: str, topic: str, payload: bytes | str
    ) -> bool:
        session = self._sessions.get(client_id)
        if session is None:
            _LOGGER.warning("Cannot publish to offline gateway %s (%s)", client_id, topic)
            return False
        await session.publish(topic, payload)
        return True

    def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.create_task(self._client_loop(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _client_loop(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer_info = writer.get_extra_info("peername")
        peer = f"{peer_info[0]}:{peer_info[1]}" if peer_info else "unknown"
        cipher = writer.get_extra_info("cipher")
        _LOGGER.debug("Incoming connection from %s (cipher=%s)", peer, cipher)
        session: MQTTClientSession | None = None

        try:
            # First packet MUST be CONNECT (0x10)
            hdr = await asyncio.wait_for(reader.readexactly(1), timeout=15.0)
            pkt_type = hdr[0] >> 4
            rem_len = await asyncio.wait_for(_read_remaining_length(reader), timeout=10.0)
            body = await asyncio.wait_for(reader.readexactly(rem_len), timeout=10.0)
            if pkt_type != 1:
                _LOGGER.warning("Expected CONNECT from %s, got type %d", peer, pkt_type)
                return

            client_id, username, keepalive = self._parse_connect(body)
            session = MQTTClientSession(reader, writer, client_id, username, peer)

            # Replace any stale session for same client_id
            old = self._sessions.get(client_id)
            if old is not None and old is not session:
                await old.close()
            self._sessions[client_id] = session

            # Send CONNACK (accepted)
            await session.send_raw(b"\x20\x02\x00\x00")
            _LOGGER.info(
                "Gateway connected: client_id=%s username=%s peer=%s keepalive=%ds",
                client_id,
                username,
                peer,
                keepalive,
            )
            if self.on_connect:
                await self.on_connect(session)

            read_timeout = max(keepalive * 2.5, 90.0) if keepalive > 0 else 180.0
            while True:
                hdr = await asyncio.wait_for(reader.readexactly(1), timeout=read_timeout)
                flags = hdr[0] & 0x0F
                pkt_type = hdr[0] >> 4
                rem_len = await _read_remaining_length(reader)
                payload = await reader.readexactly(rem_len) if rem_len else b""

                if pkt_type == 3:  # PUBLISH
                    qos = (flags >> 1) & 0x03
                    topic, off = _read_utf8(payload, 0)
                    packet_id = None
                    if qos > 0:
                        packet_id = struct.unpack_from("!H", payload, off)[0]
                        off += 2
                    msg = payload[off:]
                    if qos == 1 and packet_id is not None:
                        await session.send_raw(struct.pack("!BBH", 0x40, 2, packet_id))
                    elif qos == 2 and packet_id is not None:
                        await session.send_raw(struct.pack("!BBH", 0x50, 2, packet_id))
                    if self.on_publish:
                        await self.on_publish(session, topic, msg)

                elif pkt_type == 8:  # SUBSCRIBE
                    packet_id = struct.unpack_from("!H", payload, 0)[0]
                    off = 2
                    grants = bytearray()
                    while off < len(payload):
                        tfilter, off = _read_utf8(payload, off)
                        req_qos = payload[off]
                        off += 1
                        session.subscriptions.add(tfilter)
                        grants.append(min(req_qos, 1))
                        _LOGGER.debug("Gateway %s SUB %s", client_id, tfilter)
                    suback_body = struct.pack("!H", packet_id) + bytes(grants)
                    await session.send_raw(
                        bytes([0x90])
                        + _encode_remaining_length(len(suback_body))
                        + suback_body
                    )

                elif pkt_type == 10:  # UNSUBSCRIBE
                    packet_id = struct.unpack_from("!H", payload, 0)[0]
                    off = 2
                    while off < len(payload):
                        tfilter, off = _read_utf8(payload, off)
                        session.subscriptions.discard(tfilter)
                    await session.send_raw(struct.pack("!BBH", 0xB0, 2, packet_id))

                elif pkt_type == 12:  # PINGREQ
                    await session.send_raw(b"\xD0\x00")

                elif pkt_type == 14:  # DISCONNECT
                    _LOGGER.info("Gateway %s sent DISCONNECT", client_id)
                    break

                elif pkt_type in (4, 5, 6, 7):  # PUBACK/PUBREC/PUBREL/PUBCOMP
                    pass

        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError) as err:
            _LOGGER.debug("Connection closed for %s: %s", peer, err)
        except Exception:
            _LOGGER.exception("Unhandled error in MQTT session %s", peer)
        finally:
            if session is not None:
                if self._sessions.get(session.client_id) is session:
                    del self._sessions[session.client_id]
                if self.on_disconnect:
                    try:
                        await self.on_disconnect(session)
                    except Exception:
                        _LOGGER.exception("Error in disconnect callback")
                await session.close()
            else:
                try:
                    writer.close()
                    await writer.wait_closed()
                except Exception:
                    pass

    @staticmethod
    def _parse_connect(body: bytes) -> tuple[str, str | None, int]:
        proto_name, off = _read_utf8(body, 0)
        _proto_level = body[off]
        conn_flags = body[off + 1]
        keepalive = struct.unpack_from("!H", body, off + 2)[0]
        off += 4
        client_id, off = _read_utf8(body, off)
        if conn_flags & 0x04:  # Will Flag
            _will_topic, off = _read_utf8(body, off)
            _will_msg, off = _read_utf8(body, off)
        username = None
        if conn_flags & 0x80:  # Username Flag
            username, off = _read_utf8(body, off)
        if conn_flags & 0x40:  # Password Flag
            _password, off = _read_utf8(body, off)
        _LOGGER.debug("CONNECT proto=%s client_id=%s", proto_name, client_id)
        return client_id, username, keepalive
