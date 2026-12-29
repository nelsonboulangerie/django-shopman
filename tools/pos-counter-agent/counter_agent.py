#!/usr/bin/env python3
"""Agente local do balcão: a ponte do navegador com o hardware do caixa.

O PDV roda no navegador e o navegador não fala ESC/POS. A gaveta não tem cabo
próprio: ela pendura no RJ11 da impressora e abre quando a impressora recebe
``ESC p m t1 t2``. Como a TM-T20 é USB e o driver do sistema já é dono da
interface (é assim que o ``window.print()`` do recibo funciona), não há WebUSB
possível — brigar pela interface quebraria a impressão.

Sobra este caminho: um processo local que recebe um pedido do navegador em
``127.0.0.1`` e entrega bytes crus ao **spooler**, pela mesma fila por onde o
recibo já sai. É o mesmo cano para a gaveta (``/kick``) e para o papel
(``/print``) — comprovante de movimento de caixa hoje, DANFE NFC-e depois, que é
obrigação legal. Por isso ele é do BALCÃO e não da gaveta: a gaveta é um dos
dispositivos que ele alcança, não o escopo dele.

Zero dependências: é um processo que precisa subir junto com o balcão, todo dia,
sem ninguém olhando. ``pip install`` é uma coisa a mais para quebrar às 6h.
"""

from __future__ import annotations

import base64
import binascii
import calendar
import csv
import hashlib
import hmac
import html
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

VERSION = "1.3.0"


def build_id() -> str:
    """Impressão digital deste arquivo.

    A máquina do balcão só recebe atualização pelo download do Admin, e não há
    rede nem pendrive para conferir versões. Sem um carimbo, ninguém sabe se o
    caixa está com o agente atual — e "reinstalei e continua igual" vira meia
    hora perdida.

    Hash do conteúdo em vez de número escrito à mão: ninguém precisa lembrar de
    bumpar, e dois arquivos iguais têm o mesmo carimbo por construção.
    """
    import hashlib

    try:
        fonte = Path(__file__).resolve().read_bytes()
    except OSError:
        return "desconhecido"
    return hashlib.sha256(fonte).hexdigest()[:8]


IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"


#: Tudo do agente numa pasta só, por sistema — programa, config e log juntos.
#: A primeira versão espalhava: no Windows o programa ia para
#: `%LOCALAPPDATA%\NelsonPosCounter` e a config para uma pasta `.config` de estilo
#: Linux, escondida na pasta do usuário. Quem estivesse no balcão procurando o
#: token não acharia. Um lugar, uma resposta.
def install_dir_for(home: Path, *, windows: bool, localappdata: str = "") -> Path:
    if windows:
        return Path(localappdata or home / "AppData" / "Local") / "NelsonPosCounter"
    return home / ".local" / "share" / "nelson-pos-counter"


def config_path_for(home: Path, *, windows: bool, localappdata: str = "") -> Path:
    """Onde a config mora, por sistema.

    No Windows, junto do programa. No Linux/macOS, em ``~/.config`` — que é onde
    quem administra a máquina espera achar.
    """
    if windows:
        return install_dir_for(home, windows=True, localappdata=localappdata) / "agent.json"
    return home / ".config" / "nelson-pos-counter" / "agent.json"


INSTALL_DIR = install_dir_for(Path.home(), windows=IS_WINDOWS, localappdata=os.environ.get("LOCALAPPDATA", ""))


def legacy_config_paths(home: Path, *, windows: bool, localappdata: str = "") -> tuple[Path, ...]:
    """Onde a config já morou antes de o agente ser do balcão. Mais nova primeiro.

    O agente nasceu chutando só a gaveta e se chamava por isso. As máquinas que
    já rodam o antigo têm o ``agent.json`` gravado com o nome velho, e o token
    dele é metade de um par que o Admin guarda: gerar outro em vez de mover
    deixaria os dois lados diferentes, e o balcão passaria a levar 401 no meio
    do troco. No Windows são dois caminhos porque houve uma migração anterior —
    o programa foi para o ``%LOCALAPPDATA%`` e a config ficou na pasta
    ``.config`` de estilo Linux.
    """
    antigas = [home / ".config" / "nelson-pos-drawer" / "agent.json"]
    if windows:
        local = Path(localappdata or home / "AppData" / "Local")
        antigas.insert(0, local / "NelsonPosDrawer" / "agent.json")
    return tuple(antigas)


LEGACY_CONFIG_PATHS = legacy_config_paths(
    Path.home(), windows=IS_WINDOWS, localappdata=os.environ.get("LOCALAPPDATA", "")
)
DEFAULT_CONFIG_PATH = (
    Path(os.environ.get("COUNTER_AGENT_CONFIG") or "")
    if os.environ.get("COUNTER_AGENT_CONFIG")
    else config_path_for(Path.home(), windows=IS_WINDOWS, localappdata=os.environ.get("LOCALAPPDATA", ""))
)

LOG_PATH = INSTALL_DIR / "counter-agent.log"
JOURNAL_PATH = INSTALL_DIR / "print-relay.sqlite3"

MAX_PRINT_PAYLOAD_BYTES = 512 * 1024
MAX_HTTP_BODY_BYTES = 768 * 1024
MAX_RELAY_RESPONSE_BYTES = 768 * 1024
RELAY_CLAIM_PATH = "/api/v1/backstage/print-agent/jobs/claim/"
RELAY_ACK_PATH = "/api/v1/backstage/print-agent/jobs/{job_ref}/ack/"
#: O build que o servidor espera e o arquivo dele, pela credencial do relay (#5618).
#: Caminhos fixos: o agente nunca baixa de um endereço que veio de fora.
RELAY_RELEASE_PATH = "/api/v1/backstage/print-agent/release/"
RELAY_RELEASE_SOURCE_PATH = "/api/v1/backstage/print-agent/release/source/"
#: As origens dos apps de operador que o servidor autoriza (#5602), relidas a cada minuto.
RELAY_ORIGINS_PATH = "/api/v1/backstage/print-agent/origins/"
ORIGINS_CHECK_SECONDS = 60.0
MAX_SERVER_ORIGINS = 32
UPDATE_STATE_PATH = INSTALL_DIR / "atualizacao.json"
#: O início automático do Windows que o instalador deixou e o motivo (#5735); o boot confere no sistema.
AUTOSTART_STATE_NAME = "inicio-automatico.json"  # lido no INSTALL_DIR da hora: o teste o troca
#: De quanto em quanto tempo o agente pergunta o build esperado.
UPDATE_CHECK_SECONDS = 600.0
#: Build que não subiu só se tenta de novo depois disto: a falha pode ser do momento.
UPDATE_RETRY_SECONDS = 3600.0
#: O prazo do build novo responder no /health com o próprio carimbo.
UPDATE_TRIAL_SECONDS = 30.0
MAX_AGENT_SOURCE_BYTES = 4 * 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_IDENTITY_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.:")

logger = logging.getLogger("counter-agent")

# ── ESC/POS ───────────────────────────────────────────────────────────────

ESC = 0x1B

#: Teto do pulso, em unidades de 2ms — o que ``ESC p`` aceita por byte.
#: Não é preciosismo: mandar 255 aqui deixa o solenoide energizado por meio
#: segundo. O solenoide da gaveta é feito para pulso, não para carga contínua;
#: segurar demais aquece a bobina. O firmware satura, mas quem lê o log merece
#: ver o valor recusado em vez de descobrir no cheiro de verniz queimado.
_PULSE_UNIT_MS = 2
_PULSE_MAX_UNITS = 255


def kick_bytes(*, pin: int = 0, on_ms: int = 50, off_ms: int = 500) -> bytes:
    """Monta ``ESC p m t1 t2``.

    ``m`` escolhe o pino do conector (0 = pino 2, 1 = pino 5). ``t1``/``t2`` são
    o pulso em unidades de 2ms.

    ⚠️ **Os defaults são 50/500ms, não 25/250.** A sequência canônica da TM-T20
    é ``1B 70 00 19 FA``, e ``0x19``/``0xFA`` são 25 e 250 **unidades** — que a
    2ms cada dão 50ms e 500ms. Chamar isso de "pulso 25/250ms" é atalho comum e
    erra por metade. Esta função fala **milissegundos** porque é o que uma
    pessoa configurando entende; a conversão para unidades é problema dela.
    """
    if pin not in (0, 1):
        raise ValueError("pino da gaveta deve ser 0 (pino 2) ou 1 (pino 5)")
    on_units = _pulse_units(on_ms, "on_ms")
    off_units = _pulse_units(off_ms, "off_ms")
    return bytes([ESC, ord("p"), pin, on_units, off_units])


# ── Página de teste ───────────────────────────────────────────────────────
#
# Antes de compor recibo — e muito antes de compor DANFE, que tem leiaute
# exigido por lei — vale descobrir o que ESTA impressora faz. Esta página não
# tenta ser bonita: ela faz o papel responder três perguntas que ninguém
# consegue responder de cabeça.
#
# ⚠️ A página de código NÃO é chutada aqui. A mesma frase acentuada sai sob
# várias tabelas, rotulada. O papel diz qual está certa; escolher uma no escuro
# é como "PÃO" vira "PÎO" no balcão.

#: `ESC t n` — tabelas de caractere que interessam ao português.
_CODE_PAGES = ((3, "PC860 Portugues"), (2, "PC850 Multilingual"), (16, "WPC1252"))

#: Largura em colunas da Fonte A numa térmica de 80mm. A régua confirma.
_COLUMNS = 48

#: Até onde a régua vai. Passa de 48 de propósito: a Fonte B da TM-T20 dá 64
#: colunas, e a primeira rodada do teste voltou com "coube e sobrou espaço" —
#: sinal de que a impressora não estava na largura que assumi. Régua que para
#: onde eu chutei não descobre largura nenhuma.
_RULER_MAX = 64

#: Frase de aferição de acento. A primeira versão não discriminava: as
#: maiúsculas iam SEM acento no código-fonte (saíam iguais em qualquer tabela) e
#: entre as minúsculas só o "ã" separava as tabelas — um caractere, fácil de não
#: notar. Agora cobre maiúsculas e minúsculas e junta os acentos que MUDAM de
#: byte entre CP860, CP850 e WPC1252.
_ACCENT_SAMPLE = "PÃO ÁGUA AÇÚCAR ÊNFASE ÕRFÃ · pão água açúcar ênfase órfã"


#: Conteúdo do QR de teste. Texto neutro de propósito: o agente é genérico, e um
#: domínio de deployment cravado aqui é a mesma armadilha da origem inventada.
_QR_SAMPLE = "NELSON POS - TESTE DE QR CODE"


def test_print_bytes(*, columns: int = _COLUMNS, qr_data: str = _QR_SAMPLE) -> bytes:
    """Amostra de diagnóstico: acento, largura/alinhamento e QR nativo."""
    out = bytearray()
    out += bytes([ESC, ord("@")])  # reset

    out += _line("TESTE DE IMPRESSAO")
    out += _line("Agente do balcão - Nelson")
    out += _line("-" * columns)

    # 1) Acento: a mesma frase sob cada tabela, rotulada.
    out += _line("1) ACENTO - qual bloco saiu SEM lixo?")
    out += _line("   (compare letra a letra, inclusive as MAIUSCULAS)")
    for code, nome in _CODE_PAGES:
        out += bytes([ESC, ord("t"), code])
        out += _line(f"  [{nome}]")
        out += _encoded(f"  {_ACCENT_SAMPLE}", code)
    out += bytes([ESC, ord("t"), _CODE_PAGES[0][0]])
    out += _line("")

    # 2) Largura: a régua vai ALÉM do que assumi, senão não descobre nada.
    out += _line("2) LARGURA - ate que numero a regua chega?")
    out += _line(_ruler(_RULER_MAX))
    out += _line(_two_columns("Pao frances", "R$ 0,90", columns))
    out += _line(_two_columns("Sonho de creme", "R$ 7,50", columns))
    out += _line(_two_columns("TOTAL", "R$ 8,40", columns))
    out += _line("")

    # 3) QR nativo: se sair em branco, esta impressora precisa de QR em imagem.
    out += _line("3) QR - saiu um quadrado legivel?")
    out += _qr_code(qr_data)
    out += _line("")
    out += _line("Fim do teste.")

    out += bytes([ESC, ord("d"), 4])  # avanca antes de cortar
    out += bytes([0x1D, ord("V"), 1])  # corte parcial
    return bytes(out)


def _line(text: str) -> bytes:
    return text.encode("cp860", "replace") + b"\n"


def _encoded(text: str, code_page: int) -> bytes:
    """A frase acentuada codificada na tabela que acabou de ser selecionada."""
    encoding = {3: "cp860", 2: "cp850", 16: "cp1252"}.get(code_page, "cp860")
    return text.encode(encoding, "replace") + b"\n"


def _ruler(width: int) -> str:
    """Régua legível: marca dezenas, o resto são traços.

    `----+----1----+----2…` — quem lê o papel só precisa dizer o último número
    que apareceu inteiro, e isso dá a largura real da impressora.
    """
    marcas = []
    for i in range(1, width + 1):
        if i % 10 == 0:
            marcas.append(str(i // 10))
        elif i % 5 == 0:
            marcas.append("+")
        else:
            marcas.append("-")
    return "".join(marcas)


def _two_columns(left: str, right: str, columns: int) -> str:
    """Nome à esquerda, valor à direita, preenchendo a linha."""
    espaco = max(1, columns - len(left) - len(right))
    return f"{left}{' ' * espaco}{right}"[:columns]


def _qr_code(data: str, *, module: int = 6) -> bytes:
    """QR nativo do ESC/POS (`GS ( k`), modelo 2.

    ⚠️ O comprimento conta ``cn``, ``fn`` e ``m`` além dos dados — três bytes a
    mais. Errar isso é o defeito clássico deste comando: a impressora lê menos
    dados do que existe e imprime lixo ou nada.
    """
    payload = data.encode("utf-8")
    tamanho = len(payload) + 3
    return (
        bytes(
            [0x1D, 0x28, 0x6B, 0x04, 0x00, 0x31, 0x41, 0x32, 0x00]  # modelo 2
            + [0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x43, module]  # tamanho do modulo
            + [0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x45, 0x31]  # correcao de erro M
            + [0x1D, 0x28, 0x6B, tamanho % 256, tamanho // 256, 0x31, 0x50, 0x30]
        )
        + payload
        + bytes([0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x51, 0x30])
    )  # imprime


def _pulse_units(value_ms: int, label: str) -> int:
    units = int(value_ms) // _PULSE_UNIT_MS
    if units < 1:
        raise ValueError(f"{label} curto demais: {value_ms}ms não chega a um pulso")
    if units > _PULSE_MAX_UNITS:
        raise ValueError(f"{label} longo demais: {value_ms}ms passa do teto de {_PULSE_MAX_UNITS * _PULSE_UNIT_MS}ms")
    return units


# ── Config ────────────────────────────────────────────────────────────────


def _check_relay_fields(
    server_url: str,
    station_ref: str,
    agent_id: str,
    relay_token: str,
    *,
    where: str = "",
) -> None:
    """A mesma régua para o relay da impressora do balcão e das extras.

    ``where`` só prefixa a mensagem (``extra_printers['cozinha']: ``); para a
    config principal ele fica vazio e as mensagens saem idênticas às de sempre.
    """
    relay_values = (server_url, station_ref, agent_id, relay_token)
    if any(relay_values) and not all(relay_values):
        raise SystemExit(f"{where}relay incompleto: informe server_url, station_ref, agent_id e relay_token.")
    if server_url:
        parsed = urllib.parse.urlparse(server_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise SystemExit(f"{where}'server_url' do relay deve ser uma URL HTTPS sem credenciais.")
        if len(relay_token) < 16:
            raise SystemExit(f"{where}'relay_token' deve ter no mínimo 16 caracteres.")
        if len(station_ref) > 80 or len(agent_id) > 120:
            raise SystemExit(f"{where}station_ref/agent_id longos demais.")
        if any(c not in _IDENTITY_CHARS for c in station_ref + agent_id):
            raise SystemExit(f"{where}station_ref/agent_id contêm caracteres inválidos.")


def _poll_seconds(raw_value, *, where: str = "") -> float:
    try:
        seconds = float(raw_value or 2.0)
    except (TypeError, ValueError) as exc:
        raise SystemExit(f"{where}'relay_poll_seconds' deve ser numérico.") from exc
    if not 0.25 <= seconds <= 60:
        raise SystemExit(f"{where}'relay_poll_seconds' deve estar entre 0.25 e 60 segundos.")
    return seconds


#: O ``ref`` vira nome de arquivo (``print-relay-<ref>.sqlite3``): sem ``:``,
#: ``.`` nem barra, que o Windows ou o sistema de arquivos leriam como outra
#: coisa.
_EXTRA_REF_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


@dataclass(frozen=True)
class ExtraPrinter:
    """Uma impressora a mais que este agente atende SÓ pelo relay.

    Existe para a mesma máquina servir, além da impressora do balcão, outra
    impressora da rede — a Via Cozinha de um posto do KDS, por exemplo. O
    servidor enxerga cada uma como um Terminal com credencial própria
    (``PrintAgentCredential`` é por terminal), então cada extra carrega a SUA
    credencial e fala com o servidor pelos mesmos nomes de campo da config
    principal. Gaveta, ``/kick`` e ``/print`` continuam sendo só da impressora
    do balcão: a extra não tem rota local nenhuma.

    Os atributos espelham os que o ``RelayWorker`` lê da ``AgentConfig``, e por
    isso o mesmo worker atende as duas sem saber qual é qual.
    """

    ref: str
    queue: str
    server_url: str
    station_ref: str
    agent_id: str
    relay_token: str
    relay_poll_seconds: float = 2.0

    @property
    def relay_enabled(self) -> bool:
        return True

    @classmethod
    def from_dict(cls, raw, *, index: int, defaults: dict) -> ExtraPrinter:
        if not isinstance(raw, dict):
            raise SystemExit(f"extra_printers[{index}] deve ser um objeto.")
        ref = str(raw.get("ref") or "").strip()
        if not ref:
            raise SystemExit(f"extra_printers[{index}] sem 'ref': o nome desta impressora no agente.")
        if len(ref) > 60 or any(c not in _EXTRA_REF_CHARS for c in ref):
            raise SystemExit(f"extra_printers[{index}]: 'ref' {ref!r} inválido (até 60 letras, números, '-' ou '_').")
        where = f"extra_printers[{ref!r}]: "
        queue = str(raw.get("queue") or "").strip()
        if not queue:
            raise SystemExit(f"{where}sem 'queue': o nome da fila da impressora no sistema.")
        # O endereço do servidor é, na prática, o mesmo da impressora do balcão,
        # e o ``agent_id`` é só diagnóstico: herdar os dois poupa o gestor de
        # inventar valor. A credencial e a estação NUNCA são herdadas — são
        # justamente o que distingue esta impressora da principal.
        server_url = str(raw.get("server_url") or defaults.get("server_url") or "").strip().rstrip("/")
        station_ref = str(raw.get("station_ref") or ref).strip()
        base_agent = str(defaults.get("agent_id") or "counter-agent").strip()
        agent_id = str(raw.get("agent_id") or f"{base_agent}-{ref}").strip()
        relay_token = str(raw.get("relay_token") or "").strip()
        if not relay_token:
            raise SystemExit(f"{where}sem 'relay_token': a credencial do relay do terminal desta impressora.")
        if not server_url:
            raise SystemExit(f"{where}sem 'server_url' (nem na config principal para herdar).")
        _check_relay_fields(server_url, station_ref, agent_id, relay_token, where=where)
        poll = _poll_seconds(
            raw.get("relay_poll_seconds") or defaults.get("relay_poll_seconds"),
            where=where,
        )
        return cls(
            ref=ref,
            queue=queue,
            server_url=server_url,
            station_ref=station_ref,
            agent_id=agent_id,
            relay_token=relay_token,
            relay_poll_seconds=poll,
        )


def _invalid_extra(detail: str, *, index: int | None, item=None) -> dict:
    """Registro de uma impressora extra recusada (vai para o log, o /health e o --doctor)."""
    entry: dict = {"index": index, "state": "invalid_config", "detail": " ".join(str(detail).split())[:240]}
    ref = item.get("ref") if isinstance(item, dict) else None
    if isinstance(ref, str) and ref.strip():
        entry["ref"] = ref.strip()[:60]
    return entry


def _parse_extra_printers(raw_list, *, main: dict) -> tuple[tuple[ExtraPrinter, ...], tuple[dict, ...]]:
    """Separa as impressoras extras válidas das recusadas — sem nunca derrubar o agente.

    A config principal é validada com a rigidez de sempre e, se estiver errada,
    o agente não sobe (como hoje). Já um item de ``extra_printers`` errado é
    só ignorado: parear a impressora da cozinha não pode calar a do balcão.
    Cada item é julgado sozinho; o inválido sai daqui com o motivo.
    """
    if raw_list is None or raw_list == []:
        return (), ()
    if not isinstance(raw_list, list):
        return (), (_invalid_extra("'extra_printers' deve ser uma lista de impressoras.", index=None),)
    printers: list[ExtraPrinter] = []
    invalid: list[dict] = []
    refs: set[str] = set()
    stations = {main["station_ref"]} if main.get("station_ref") else set()
    for index, item in enumerate(raw_list):
        try:
            printer = ExtraPrinter.from_dict(item, index=index, defaults=main)
        except SystemExit as exc:
            invalid.append(_invalid_extra(str(exc), index=index, item=item))
            continue
        # Comparado sem caixa: o ``ref`` vira nome de arquivo, e o Windows e o
        # macOS não distinguem ``Cozinha`` de ``cozinha``. A primeira fica.
        if printer.ref.lower() in refs:
            invalid.append(
                _invalid_extra(
                    f"extra_printers: 'ref' {printer.ref!r} repetido; cada impressora precisa de um nome só dela.",
                    index=index,
                    item=item,
                )
            )
            continue
        # Duas threads pedindo trabalho pelo MESMO terminal disputariam a fila
        # dele, e nenhuma das duas saberia que a outra existe.
        if printer.station_ref in stations:
            invalid.append(
                _invalid_extra(
                    f"extra_printers[{printer.ref!r}]: a estação {printer.station_ref!r} já é atendida por "
                    "outra impressora desta config.",
                    index=index,
                    item=item,
                )
            )
            continue
        refs.add(printer.ref.lower())
        stations.add(printer.station_ref)
        printers.append(printer)
    return tuple(printers), tuple(invalid)


def journal_path_for(printer_ref: str) -> Path:
    """Diário anti-duplicação de uma impressora extra.

    A do balcão segue em ``JOURNAL_PATH`` (``print-relay.sqlite3``) para não
    perder o histórico de quem já está instalado; cada extra tem o seu arquivo,
    e assim um trabalho da cozinha nunca se confunde com um do balcão.
    """
    return JOURNAL_PATH.with_name(f"print-relay-{printer_ref}.sqlite3")


def _origem_normalizada(candidate) -> str:
    """``scheme://host[:porta]`` sem barra final, ou ``""`` se não for uma origem web."""
    origin = str(candidate or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(origin)
    if (
        not origin
        or parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return ""
    return origin


@dataclass(frozen=True)
class AgentConfig:
    """Fatos da MÁQUINA do balcão — e só eles.

    O pulso e a política (abre na venda? adapter?) moram no Django, por
    terminal, e chegam no request. Se morassem aqui também, um dia os dois
    discordariam e ninguém saberia qual manda.
    """

    queue: str
    token: str
    port: int = 47811
    host: str = "127.0.0.1"
    allowed_origins: tuple[str, ...] = field(default_factory=tuple)
    server_url: str = ""
    station_ref: str = ""
    agent_id: str = ""
    relay_token: str = ""
    relay_poll_seconds: float = 2.0
    #: Como ESTA gaveta reporta o estado. `None` = ainda não medido, e aí o
    #: agente responde "não sei" em vez de chutar.
    #:
    #: ⚠️ A polaridade NÃO é constante entre montagens. No balcão da Nelson
    #: medimos fechada=0x16 (bit ligado) e aberta=0x12 (bit desligado) — o
    #: INVERSO do que a leitura ingênua do manual sugere. Cravar isso em
    #: constante faria o alerta gritar o dia todo com a gaveta fechada e ficar
    #: mudo quando ela ficasse aberta de verdade: pior que não ter alerta.
    drawer_status: dict | None = None
    #: Impressoras a mais, atendidas só pelo relay (ver ``ExtraPrinter``).
    #: Vazio em toda config anterior a elas: nada muda para quem não as usa.
    extra_printers: tuple[ExtraPrinter, ...] = ()
    #: Itens de ``extra_printers`` recusados na leitura, com o motivo. Não
    #: impedem o agente de subir: aparecem no log, no /health e no --doctor.
    invalid_extra_printers: tuple[dict, ...] = ()

    @classmethod
    def load(cls, path: Path) -> AgentConfig:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise SystemExit(
                f"config não encontrada em {path}.\n"
                "Rode 'python3 counter_agent.py --install' ou aponte COUNTER_AGENT_CONFIG para o arquivo."
            ) from exc
        except json.JSONDecodeError as exc:
            raise SystemExit(f"config inválida em {path}: {exc}") from exc
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict) -> AgentConfig:
        queue = str(raw.get("queue") or "").strip()
        token = str(raw.get("token") or "").strip()
        if not queue:
            raise SystemExit("config sem 'queue': o nome da fila CUPS da impressora.")
        # Sem token o agente é um botão de abrir gaveta exposto a qualquer aba
        # que o balcão abrir. Recusar é a única resposta honesta.
        if len(token) < 16:
            raise SystemExit("config sem 'token' (mínimo 16 caracteres).")
        origins = raw.get("allowed_origins") or []
        if not isinstance(origins, list):
            raise SystemExit("'allowed_origins' deve ser uma lista de origens.")
        normalized_origins = []
        for candidate in origins:
            origin = _origem_normalizada(candidate)
            if not origin:
                raise SystemExit(f"origem inválida em 'allowed_origins': {str(candidate).strip()!r}.")
            normalized_origins.append(origin)
        host = str(raw.get("host") or "127.0.0.1").strip().lower()
        if host not in _LOOPBACK_HOSTS:
            raise SystemExit("config 'host' deve ser loopback: 127.0.0.1, ::1 ou localhost.")

        server_url = str(raw.get("server_url") or "").strip().rstrip("/")
        station_ref = str(raw.get("station_ref") or "").strip()
        agent_id = str(raw.get("agent_id") or "").strip()
        relay_token = str(raw.get("relay_token") or "").strip()
        _check_relay_fields(server_url, station_ref, agent_id, relay_token)
        relay_poll_seconds = _poll_seconds(raw.get("relay_poll_seconds"))
        extra_printers, invalid_extra_printers = _parse_extra_printers(
            raw.get("extra_printers"),
            main={
                "server_url": server_url,
                "station_ref": station_ref,
                "agent_id": agent_id,
                "relay_poll_seconds": relay_poll_seconds,
            },
        )
        return cls(
            queue=queue,
            token=token,
            port=int(raw.get("port") or 47811),
            host=host,
            allowed_origins=tuple(normalized_origins),
            server_url=server_url,
            station_ref=station_ref,
            agent_id=agent_id,
            relay_token=relay_token,
            relay_poll_seconds=relay_poll_seconds,
            drawer_status=raw.get("drawer_status") or None,
            extra_printers=extra_printers,
            invalid_extra_printers=invalid_extra_printers,
        )

    @property
    def relay_enabled(self) -> bool:
        return bool(self.server_url)

    @property
    def trava_armada(self) -> bool:
        """Só a medição do pino da gaveta arma a trava (a antiga gravava o XOR do byte inteiro)."""
        cfg = self.drawer_status or {}
        return (
            cfg.get("query") == _PERGUNTA_DA_GAVETA
            and cfg.get("mask") == _BIT_DA_GAVETA
            and cfg.get("closed_value") in (0, _BIT_DA_GAVETA)
        )

    def estado_da_gaveta(self, byte: int | None) -> bool | None:
        """True = aberta. `None` = sem medição do pino ou byte que não é status: não sabemos.

        Devolver `None` em vez de um palpite e o ponto: alerta de gaveta aberta
        que erra a polaridade grita o dia inteiro com a gaveta fechada, e a
        pessoa aprende a ignorar - matando junto o aviso legitimo.
        """
        if not self.trava_armada or not _status_valido(byte):  # a fonte já valida; aqui é defesa
            return None
        return (byte & _BIT_DA_GAVETA) != self.drawer_status["closed_value"]

    def allows(self, origin: str) -> bool:
        # Processos locais sem cabeçalho Origin continuam podendo usar a API
        # com o token. Já uma aba do navegador só ganha efeitos se sua origem
        # estiver explicitamente cadastrada: lista vazia nunca significa
        # "qualquer site".
        if not origin:
            return True
        if not self.allowed_origins:
            return False
        return (origin or "").rstrip("/") in self.allowed_origins


# ── Spooler ───────────────────────────────────────────────────────────────
#
# Duas implementações, não três. Linux e macOS falam CUPS e usam o MESMO
# comando; só o Windows tem spooler próprio.
#
# ⚠️ O macOS quase ficou de fora por um erro de leitura meu: `lpadmin -m raw`
# responde "Filas brutas não são mais compatíveis com o macOS", e eu li isso
# como "não dá para mandar bytes crus". O que a Apple removeu foi o **driver**
# raw; a **opção de job** `-o raw` continua existindo, e numa fila sem driver
# ela entrega os bytes intactos. Medido: `1b 70 00 19 fa` chegou inteiro.


class SpoolerError(RuntimeError):
    pass


class SpoolerUncertainError(SpoolerError):
    """O agente não sabe se o spooler aceitou antes de a chamada falhar."""


def send_raw(payload: bytes, *, queue: str, title: str = "cash-drawer") -> str:
    """Entrega bytes crus à fila e devolve o id do job."""
    if IS_WINDOWS:
        return _send_raw_windows(payload, queue=queue, title=title)
    return _send_raw_cups(payload, queue=queue, title=title)


def _send_raw_cups(payload: bytes, *, queue: str, title: str) -> str:
    """Linux e macOS.

    ``-o raw`` é o ponto todo: sem ele o CUPS tenta *interpretar* o conteúdo e
    o filtro de texto transforma os cinco bytes em cinco bytes impressos.
    """
    lp = shutil.which("lp")
    if not lp:
        raise SpoolerError("comando 'lp' não encontrado — CUPS instalado?")
    try:
        completed = subprocess.run(
            [lp, "-d", queue, "-o", "raw", "-t", title, "-"],
            input=payload,
            capture_output=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        # O processo pode ter sido aceito pelo CUPS antes do timeout. Repetir
        # automaticamente aqui pode imprimir duas etiquetas.
        raise SpoolerUncertainError(f"fila '{queue}' não respondeu em 10s") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or b"").decode("utf-8", "replace").strip()
        raise SpoolerError(detail or f"lp saiu com código {completed.returncode}")
    return _job_id(completed.stdout)


def _send_raw_windows(payload: bytes, *, queue: str, title: str) -> str:
    """Windows, pelo spooler do sistema (winspool), via ctypes.

    O datatype ``RAW`` é o equivalente do ``-o raw`` do CUPS: diz ao spooler
    para entregar os bytes ao dispositivo sem passar pelo driver de impressão.
    ctypes em vez de pywin32 porque o agente não tem dependências — o balcão
    não é lugar de `pip install` às 6h da manhã.
    """
    import ctypes
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class DOC_INFO_1(ctypes.Structure):
        _fields_ = [
            ("pDocName", wintypes.LPWSTR),
            ("pOutputFile", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
        ]

    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    # As de HANDLE puro funcionam hoje por acaso: recebem um objeto ctypes, nao
    # um int cru. Declaradas mesmo assim - a hora em que alguem passar um int
    # (foi o que quebrou a leitura da gaveta) e a hora em que ninguem lembra
    # desta distincao.
    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.StartPagePrinter.restype = wintypes.BOOL
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndPagePrinter.restype = wintypes.BOOL
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL
    winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(DOC_INFO_1)]
    winspool.WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]

    def _fail(step: str, *, uncertain: bool = False) -> SpoolerError:
        error = SpoolerUncertainError if uncertain else SpoolerError
        return error(f"{step} falhou (erro {ctypes.get_last_error()}) na fila '{queue}'")

    handle = wintypes.HANDLE()
    if not winspool.OpenPrinterW(queue, ctypes.byref(handle), None):
        raise _fail("abrir a impressora")
    try:
        job = winspool.StartDocPrinterW(handle, 1, ctypes.byref(DOC_INFO_1(title, None, "RAW")))
        if not job:
            raise _fail("iniciar o trabalho")
        page_started = False
        try:
            if not winspool.StartPagePrinter(handle):
                raise _fail("iniciar a página", uncertain=True)
            page_started = True
            written = wintypes.DWORD(0)
            # Comprimento explícito: `create_string_buffer(payload)` sozinho
            # acrescenta um NUL no fim, e um sexto byte indo para a impressora
            # não é o que o manual manda.
            buffer = ctypes.create_string_buffer(payload, len(payload))
            if not winspool.WritePrinter(handle, buffer, len(payload), ctypes.byref(written)):
                raise _fail("escrever na impressora", uncertain=True)
            if written.value != len(payload):
                raise SpoolerUncertainError(f"spooler aceitou {written.value} de {len(payload)} bytes")
            if not winspool.EndPagePrinter(handle):
                raise _fail("encerrar a página", uncertain=True)
            page_started = False
        except BaseException:
            if page_started:
                winspool.EndPagePrinter(handle)
            winspool.EndDocPrinter(handle)
            raise
        if not winspool.EndDocPrinter(handle):
            raise _fail("encerrar o trabalho", uncertain=True)
    finally:
        winspool.ClosePrinter(handle)
    return str(job)


def _job_id(stdout: bytes) -> str:
    # "request id is FILA-42 (1 file(s))" — nunca deixe a falta do id derrubar
    # um kick que já saiu.
    text = (stdout or b"").decode("utf-8", "replace")
    marker = "request id is "
    if marker in text:
        return text.split(marker, 1)[1].split(" ", 1)[0].strip()
    return ""


def probe_queue(queue: str) -> dict:
    """A fila existe e aceita trabalho?

    Isto é o quanto dá para saber sem dispositivo na mão. Se a gaveta está plugada
    no RJ11 da impressora, ou se abriu, esta sonda **não** sabe — a resposta
    viria pelo canal bidirecional, que um job de spool não tem. Quem confirma é
    o olho do operador no teste de gaveta.
    """
    if IS_WINDOWS:
        return _probe_queue_windows(queue)
    return _probe_queue_cups(queue)


def _probe_queue_windows(queue: str) -> dict:
    import ctypes
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    # As de HANDLE puro funcionam hoje por acaso: recebem um objeto ctypes, nao
    # um int cru. Declaradas mesmo assim - a hora em que alguem passar um int
    # (foi o que quebrou a leitura da gaveta) e a hora em que ninguem lembra
    # desta distincao.
    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.StartPagePrinter.restype = wintypes.BOOL
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndPagePrinter.restype = wintypes.BOOL
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL
    handle = wintypes.HANDLE()
    if not winspool.OpenPrinterW(queue, ctypes.byref(handle), None):
        return {"ok": False, "accepting": False, "reason": f"impressora '{queue}' não encontrada no Windows"}
    winspool.ClosePrinter(handle)
    return {"ok": True, "accepting": True, "reason": ""}


def _probe_queue_cups(queue: str) -> dict:
    lpstat = shutil.which("lpstat")
    if not lpstat:
        return {"ok": False, "accepting": False, "reason": "comando 'lpstat' não encontrado"}
    try:
        completed = subprocess.run([lpstat, "-a", queue], capture_output=True, timeout=10)
    except subprocess.TimeoutExpired:
        return {"ok": False, "accepting": False, "reason": "CUPS não respondeu em 10s"}
    out = (completed.stdout or b"").decode("utf-8", "replace").strip()
    err = (completed.stderr or b"").decode("utf-8", "replace").strip()
    if completed.returncode != 0:
        return {"ok": False, "accepting": False, "reason": err or f"fila '{queue}' desconhecida"}
    accepting = "accepting requests" in out and "not accepting" not in out
    return {
        "ok": accepting,
        "accepting": accepting,
        "reason": "" if accepting else (out or f"fila '{queue}' não está aceitando trabalho"),
    }


# ── O papel saiu? ─────────────────────────────────────────────────────────
#
# "OK" do /print era o spooler aceitar os bytes, e o spooler aceita trabalho com
# a impressora sem papel, de tampa aberta ou desligada: a tela dizia "impressa"
# e o cliente saía sem a nota (DEV-2026-1490). A impressora responde ao mesmo
# status em tempo real que a trava da gaveta lê (`DLE EOT n`), então o agente
# pergunta antes de mandar (impressora com problema não recebe trabalho que
# sairia depois, sozinho) e depois (o trabalho saiu da fila e ela segue sem
# erro). Sem resposta da impressora, a verdade é "enviado, sem confirmação".

#: O que cada bit do status diz ao operador, na ordem em que se confere.
#: ``(pergunta, máscara, frase)``; a frase é a que a tela mostra.
_PROBLEMAS_DO_PAPEL = (
    (4, 0x60, "Impressora sem papel. Troque a bobina e imprima de novo."),
    (2, 0x20, "Impressora sem papel. Troque a bobina e imprima de novo."),
    (2, 0x04, "Tampa da impressora aberta. Feche a tampa e imprima de novo."),
    (3, 0x08, "O cortador da impressora travou. Desligue e ligue a impressora e imprima de novo."),
    (3, 0x60, "A impressora está com erro. Desligue e ligue a impressora e imprima de novo."),
    (2, 0x40, "A impressora está com erro. Desligue e ligue a impressora e imprima de novo."),
)

#: Quanto o agente espera o trabalho sair da fila antes de dizer que não saiu.
PRAZO_DA_FILA = 10.0

#: A estação cuja impressora não respondeu ao status não pergunta de novo por
#: este tempo: cada pergunta sem resposta custa segundos no balcão.
SILENCIO_DO_STATUS = 600.0

_status_mudo_ate = 0.0
_status_trava = threading.Lock()


def _status_valido(byte: int | None) -> bool:
    """Byte de status ESC/POS: bits 1 e 4 sempre ligados, 0 e 7 sempre desligados."""
    return byte is not None and (byte & 0x93) == 0x12


def _problema_da_impressora(config) -> tuple[str, bool]:
    """``(frase do problema ou "", a impressora respondeu?)``.

    Pergunta primeiro o status offline (tampa, papel, erro); se ele não vem, a
    impressora não informa estado nesta estação e nada mais se pergunta.
    """
    global _status_mudo_ate
    with _status_trava:
        if time.monotonic() < _status_mudo_ate:
            return "", False
    lidos: dict[int, int] = {}
    byte, motivo = _ler_estado(config, query=_status_query(2))
    if byte is None:  # os leitores só devolvem byte de status (`_status_lido`)
        if motivo != _CANAL_OCUPADO:  # canal ocupado não é impressora muda
            with _status_trava:
                _status_mudo_ate = time.monotonic() + SILENCIO_DO_STATUS
        return "", False
    lidos[2] = byte
    for n in (4, 3) if byte & 0x40 else (4,):
        lido, _motivo = _ler_estado(config, query=_status_query(n))
        if lido is not None:
            lidos[n] = lido
    for n, mascara, frase in _PROBLEMAS_DO_PAPEL:
        if n in lidos and lidos[n] & mascara:
            return frase, True
    return "", True


def _trabalho_na_fila(queue: str, job: str) -> bool | None:
    """O trabalho ainda está na fila? ``None`` quando o sistema não diz."""
    if not job:
        return None
    if IS_WINDOWS:
        return _trabalho_na_fila_windows(queue, job)
    lpstat = shutil.which("lpstat")
    if not lpstat:
        return None
    try:
        completed = subprocess.run([lpstat, "-o", queue], capture_output=True, timeout=5)
    except subprocess.TimeoutExpired:
        return None
    if completed.returncode != 0:
        return None
    linhas = (completed.stdout or b"").decode("utf-8", "replace").split()
    return job in linhas


def _trabalho_na_fila_windows(queue: str, job: str) -> bool | None:
    import ctypes
    from ctypes import wintypes

    try:
        job_id = int(job)
    except ValueError:
        return None
    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL
    winspool.GetJobW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    winspool.GetJobW.restype = wintypes.BOOL
    handle = wintypes.HANDLE()
    if not winspool.OpenPrinterW(queue, ctypes.byref(handle), None):
        return None
    try:
        needed = wintypes.DWORD(0)
        if winspool.GetJobW(handle, job_id, 1, None, 0, ctypes.byref(needed)):
            return True
        erro = ctypes.get_last_error()
        # 122 = o trabalho existe (só faltou o buffer); 87 = o spooler não o acha mais.
        if erro == 122:
            return True
        if erro == 87:
            return False
        return None
    finally:
        winspool.ClosePrinter(handle)


def _esperar_a_fila(queue: str, job: str) -> bool | None:
    """``True`` quando o trabalho saiu da fila, ``False`` se ficou preso, ``None`` se não dá para saber."""
    limite = time.monotonic() + PRAZO_DA_FILA
    while True:
        na_fila = _trabalho_na_fila(queue, job)
        if na_fila is None:
            return None
        if not na_fila:
            return True
        if time.monotonic() >= limite:
            return False
        time.sleep(0.25)


# ── Relay HTTPS de saída ──────────────────────────────────────────────────


class RelayError(RuntimeError):
    """Falha segura do protocolo do relay (nunca inclui token nem payload)."""


class RelayTransportError(RelayError):
    pass


class _NoRelayRedirect(urllib.request.HTTPRedirectHandler):
    """Não deixa um 30x encaminhar o Bearer para outro host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RelayInvalidJob(RelayError):
    def __init__(
        self,
        message: str,
        *,
        job_ref: str = "",
        payload_sha256: str = "",
        lease_token: str = "",
        attempt: int = 0,
    ) -> None:
        super().__init__(message)
        self.job_ref = job_ref
        self.payload_sha256 = payload_sha256
        self.lease_token = lease_token
        self.attempt = attempt


@dataclass(frozen=True)
class RelayJob:
    job_ref: str
    attempt: int
    title: str
    payload: bytes
    payload_sha256: str
    lease_token: str
    content_sha256: str = ""

    @classmethod
    def from_claim(cls, raw: dict) -> RelayJob:
        if not isinstance(raw, dict):
            raise RelayInvalidJob("claim não devolveu um objeto JSON")
        job_ref = str(raw.get("job_ref") or "").strip()
        payload_sha256 = str(raw.get("payload_sha256") or "").strip().lower()
        lease_token = str(raw.get("lease_token") or "").strip()
        if not job_ref or len(job_ref) > 200 or any(c not in _IDENTITY_CHARS for c in job_ref):
            raise RelayInvalidJob("job_ref ausente ou inválido")
        if not 20 <= len(lease_token) <= 128:
            raise RelayInvalidJob("lease_token ausente ou inválido", job_ref=job_ref)
        if len(payload_sha256) != 64 or any(c not in "0123456789abcdef" for c in payload_sha256):
            raise RelayInvalidJob(
                "payload_sha256 ausente ou inválido",
                job_ref=job_ref,
                lease_token=lease_token,
            )
        try:
            attempt = int(raw.get("attempt"))
        except (TypeError, ValueError) as exc:
            raise RelayInvalidJob(
                "attempt ausente ou inválido",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
            ) from exc
        if attempt < 1:
            raise RelayInvalidJob(
                "attempt ausente ou inválido",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
            )
        # `payload_b64` é o contrato canônico. `content_base64` é aceito só
        # para uma implantação gradual de servidores que usaram esse nome na
        # primeira revisão do endpoint.
        encoded = raw.get("payload_b64")
        if encoded is None:
            encoded = raw.get("content_base64")
        if not isinstance(encoded, str) or not encoded:
            raise RelayInvalidJob(
                "payload_b64 ausente",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        # Recusa antes de decodificar uma representação que jamais caberia no
        # teto RAW. O pequeno excesso cobre padding e quebras rejeitadas pelo
        # validate=True.
        max_b64 = ((MAX_PRINT_PAYLOAD_BYTES + 2) // 3) * 4
        if len(encoded) > max_b64:
            raise RelayInvalidJob(
                "payload excede 512 KiB",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        try:
            payload = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise RelayInvalidJob(
                "payload_b64 inválido",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            ) from exc
        if not payload:
            raise RelayInvalidJob(
                "payload vazio",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        if len(payload) > MAX_PRINT_PAYLOAD_BYTES:
            raise RelayInvalidJob(
                "payload excede 512 KiB",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        declared_size = raw.get("payload_size")
        if declared_size is not None:
            try:
                declared_size = int(declared_size)
            except (TypeError, ValueError) as exc:
                raise RelayInvalidJob(
                    "payload_size inválido",
                    job_ref=job_ref,
                    payload_sha256=payload_sha256,
                    lease_token=lease_token,
                    attempt=attempt,
                ) from exc
            if declared_size != len(payload):
                raise RelayInvalidJob(
                    "payload_size não confere",
                    job_ref=job_ref,
                    payload_sha256=payload_sha256,
                    lease_token=lease_token,
                    attempt=attempt,
                )
        actual = hashlib.sha256(payload).hexdigest()
        if not hmac.compare_digest(actual, payload_sha256):
            raise RelayInvalidJob(
                "payload_sha256 não confere",
                job_ref=job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        return cls(
            job_ref=job_ref,
            attempt=attempt,
            title=" ".join(str(raw.get("title") or raw.get("kind") or "documento").split())[:60],
            payload=payload,
            payload_sha256=payload_sha256,
            lease_token=lease_token,
            content_sha256=str(raw.get("content_sha256") or "")[:128],
        )


@dataclass(frozen=True)
class RelayJournalEntry:
    job_ref: str
    payload_sha256: str
    lease_token: str
    attempt: int
    state: str
    spooler_job_id: str
    detail: str
    acknowledged: int


class RelayJournal:
    """Journal mínimo: sem payload/credencial permanente; lease local em 0600."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._setup()
        self.recover_incomplete()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _setup(self) -> None:
        with self._connect() as db:
            # O journal contém o lease bruto necessário para refazer ACK depois
            # de restart. DELETE evita um arquivo `-wal` lateral com permissão
            # própria; o banco principal é 0600.
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA secure_delete=ON")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS print_jobs (
                    job_ref TEXT PRIMARY KEY,
                    payload_sha256 TEXT NOT NULL,
                    lease_token TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    spooler_job_id TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            # Upgrade defensivo para qualquer banco criado por uma revisão de
            # desenvolvimento anterior a ACK persistente.
            columns = {str(row[1]) for row in db.execute("PRAGMA table_info(print_jobs)").fetchall()}
            if "lease_token" not in columns:
                db.execute("ALTER TABLE print_jobs ADD COLUMN lease_token TEXT NOT NULL DEFAULT ''")
            if "acknowledged" not in columns:
                db.execute("ALTER TABLE print_jobs ADD COLUMN acknowledged INTEGER NOT NULL DEFAULT 0")
            if "attempt" not in columns:
                db.execute("ALTER TABLE print_jobs ADD COLUMN attempt INTEGER NOT NULL DEFAULT 0")
        try:
            self.path.chmod(0o600)
        except OSError:
            logger.warning("não foi possível restringir permissões de %s", self.path, exc_info=True)

    def recover_incomplete(self) -> int:
        """Converte resíduos de processo morto em ACKs terminais seguros."""
        now = time.time()
        with self._connect() as db:
            spooling = db.execute(
                """
                UPDATE print_jobs
                   SET state = 'uncertain',
                       detail = 'agente reiniciou durante envio ao spooler',
                       acknowledged = 0,
                       updated_at = ?
                 WHERE state = 'spooling'
                """,
                (now,),
            )
            # `claimed` foi persistido antes de `spooling`: aqui temos certeza
            # de que o spooler ainda não foi chamado, portanto é falha (não
            # incerteza) e o servidor pode propor nova tentativa auditada.
            claimed = db.execute(
                """
                UPDATE print_jobs
                   SET state = 'failed',
                       detail = 'agente reiniciou antes de chamar o spooler',
                       acknowledged = 0,
                       updated_at = ?
                 WHERE state = 'claimed'
                """,
                (now,),
            )
            return spooling.rowcount + claimed.rowcount

    def get(self, job_ref: str) -> RelayJournalEntry | None:
        with self._connect() as db:
            row = db.execute(
                """
                SELECT job_ref, payload_sha256, lease_token, attempt, state,
                       spooler_job_id, detail, acknowledged
                  FROM print_jobs WHERE job_ref = ?
                """,
                (job_ref,),
            ).fetchone()
        if row is None:
            return None
        return RelayJournalEntry(**dict(row))

    def _same_or_rotate_attempt(
        self,
        entry: RelayJournalEntry,
        *,
        payload_sha256: str,
        lease_token: str,
        attempt: int,
        target_state: str,
        detail: str = "",
    ) -> RelayJournalEntry:
        """Aceita redelivery igual ou retry seguro depois de falha ACKed."""
        if not hmac.compare_digest(entry.payload_sha256, payload_sha256):
            raise RelayInvalidJob(
                "job_ref reapareceu com outro payload_sha256",
                job_ref=entry.job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        if hmac.compare_digest(entry.lease_token, lease_token):
            if entry.attempt != attempt:
                raise RelayInvalidJob(
                    "mesmo lease reapareceu com outro attempt",
                    job_ref=entry.job_ref,
                    payload_sha256=payload_sha256,
                    lease_token=lease_token,
                    attempt=attempt,
                )
            return entry

        # O backend reutiliza o PrintJob/ref em retry de falha comprovada. Só
        # essa combinação prova que o papel anterior NÃO foi aceito e que o ACK
        # respectivo chegou. Submitted/uncertain/ACK pendente ficam fechados.
        if not (entry.state == "failed" and entry.acknowledged == 1 and attempt > entry.attempt):
            raise RelayInvalidJob(
                "novo lease recusado: ocorrência anterior não é failed ACKed",
                job_ref=entry.job_ref,
                payload_sha256=payload_sha256,
                lease_token=lease_token,
                attempt=attempt,
            )
        safe_detail = " ".join(str(detail).split())[:240]
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE print_jobs
                   SET lease_token = ?, attempt = ?, state = ?,
                       spooler_job_id = '', detail = ?, acknowledged = 0,
                       updated_at = ?
                 WHERE job_ref = ? AND payload_sha256 = ?
                   AND lease_token = ? AND attempt = ?
                   AND state = 'failed' AND acknowledged = 1
                """,
                (
                    lease_token,
                    attempt,
                    target_state,
                    safe_detail,
                    time.time(),
                    entry.job_ref,
                    payload_sha256,
                    entry.lease_token,
                    entry.attempt,
                ),
            )
            if cursor.rowcount != 1:
                raise RelayError("retry concorreu com outra transição do journal")
        rotated = self.get(entry.job_ref)
        assert rotated is not None
        return rotated

    def record_claimed(self, job: RelayJob) -> RelayJournalEntry:
        now = time.time()
        with self._connect() as db:
            db.execute(
                """
                INSERT OR IGNORE INTO print_jobs
                    (job_ref, payload_sha256, lease_token, attempt, state,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, 'claimed', ?, ?)
                """,
                (
                    job.job_ref,
                    job.payload_sha256,
                    job.lease_token,
                    job.attempt,
                    now,
                    now,
                ),
            )
        entry = self.get(job.job_ref)
        assert entry is not None
        return self._same_or_rotate_attempt(
            entry,
            payload_sha256=job.payload_sha256,
            lease_token=job.lease_token,
            attempt=job.attempt,
            target_state="claimed",
        )

    def record_rejected(
        self,
        *,
        job_ref: str,
        payload_sha256: str,
        lease_token: str,
        attempt: int,
        detail: str,
    ) -> RelayJournalEntry:
        now = time.time()
        safe_detail = " ".join(str(detail).split())[:240]
        with self._connect() as db:
            db.execute(
                """
                INSERT OR IGNORE INTO print_jobs
                    (job_ref, payload_sha256, lease_token, attempt, state, detail,
                     acknowledged, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'failed', ?, 0, ?, ?)
                """,
                (
                    job_ref,
                    payload_sha256,
                    lease_token,
                    attempt,
                    safe_detail,
                    now,
                    now,
                ),
            )
        entry = self.get(job_ref)
        assert entry is not None
        return self._same_or_rotate_attempt(
            entry,
            payload_sha256=payload_sha256,
            lease_token=lease_token,
            attempt=attempt,
            target_state="failed",
            detail=safe_detail,
        )

    def begin_spooling(self, job_ref: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE print_jobs SET state = 'spooling', updated_at = ?
                 WHERE job_ref = ? AND state = 'claimed'
                """,
                (time.time(), job_ref),
            )
            return cursor.rowcount == 1

    def set_result(
        self,
        job_ref: str,
        state: str,
        *,
        spooler_job_id: str = "",
        detail: str = "",
    ) -> None:
        if state not in {"submitted_to_spooler", "failed", "uncertain"}:
            raise ValueError(f"estado inválido do journal: {state}")
        safe_detail = " ".join(str(detail).split())[:240]
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE print_jobs
                 SET state = ?, spooler_job_id = ?, detail = ?,
                       acknowledged = 0, updated_at = ?
                 WHERE job_ref = ? AND state = 'spooling'
                """,
                (state, str(spooler_job_id)[:160], safe_detail, time.time(), job_ref),
            )
            if cursor.rowcount != 1:
                raise RelayError("resultado perdeu a posse do estado spooling")

    def pending_acknowledgements(self) -> list[RelayJournalEntry]:
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT job_ref, payload_sha256, lease_token, attempt, state,
                       spooler_job_id, detail, acknowledged
                  FROM print_jobs
                 WHERE acknowledged = 0
                   AND lease_token != ''
                   AND state IN ('submitted_to_spooler', 'failed', 'uncertain')
                 ORDER BY updated_at, job_ref
                """
            ).fetchall()
        return [RelayJournalEntry(**dict(row)) for row in rows]

    def mark_acknowledged(self, job_ref: str) -> None:
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE print_jobs SET acknowledged = 1, updated_at = ?
                 WHERE job_ref = ?
                """,
                (time.time(), job_ref),
            )
            if cursor.rowcount != 1:
                raise RelayError("ACK refere job ausente do journal")

    def counts(self) -> dict[str, int]:
        with self._connect() as db:
            rows = db.execute("SELECT state, COUNT(*) AS amount FROM print_jobs GROUP BY state").fetchall()
        return {str(row["state"]): int(row["amount"]) for row in rows}


def _relay_http_post(
    config: AgentConfig,
    path: str,
    payload: dict,
    *,
    timeout: float = 10.0,
) -> tuple[int, dict | None]:
    """POST autenticado; mensagens de erro nunca ecoam corpo ou credencial."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        config.server_url + path,
        data=body,
        headers={
            "Authorization": f"Bearer {config.relay_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"nelson-counter-agent/{VERSION} ({build_id()})",
        },
        method="POST",
    )
    try:
        opener = urllib.request.build_opener(_NoRelayRedirect())
        with opener.open(request, timeout=timeout) as response:
            response_status = getattr(response, "status", None)
            status = int(response_status if response_status is not None else response.getcode())
            if status == 204:
                return status, None
            raw = response.read(MAX_RELAY_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise RelayTransportError(f"servidor respondeu HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RelayTransportError("não foi possível alcançar o servidor do relay") from exc
    if len(raw) > MAX_RELAY_RESPONSE_BYTES:
        raise RelayTransportError("resposta do relay grande demais")
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RelayTransportError("resposta do relay não é JSON") from exc
    if not isinstance(decoded, dict):
        raise RelayTransportError("resposta do relay não é um objeto")
    return status, decoded


class RelayWorker:
    def __init__(
        self,
        config: AgentConfig,
        *,
        journal: RelayJournal,
        post=_relay_http_post,
        spool=send_raw,
        atualizador: Atualizador | None = None,
    ) -> None:
        if not config.relay_enabled:
            raise ValueError("relay não configurado")
        self.config = config
        self.journal = journal
        self.post = post
        self.spool = spool
        self.health = "unknown"
        self._next_health_probe = 0.0
        self.atualizador = atualizador

    def _metadata(self) -> dict:
        meta = {
            # O servidor autentica/deriva a identidade da credencial. Estes
            # campos são apenas diagnóstico e nunca fonte de autorização.
            "station_ref": self.config.station_ref,
            "agent_id": self.config.agent_id,
            "version": VERSION,
            "build": build_id(),
            "queue": self.config.queue[:160],
            "health": self.health,
        }
        # Só depois de o servidor dizer o build esperado: o servidor antigo recusa campo que não conhece.
        if self.atualizador is not None and self.atualizador.conhece_o_servidor():
            meta["update"] = self.atualizador.snapshot()
        if INICIO_AUTOMATICO.get("mode") and self.atualizador is not None and self.atualizador.servidor_aceita("autostart"):
            meta["autostart"] = dict(INICIO_AUTOMATICO)
        return meta

    def _ack(
        self,
        *,
        job_ref: str,
        lease_token: str,
        payload_sha256: str,
        status: str,
        spooler_job_id: str = "",
        detail: str = "",
    ) -> None:
        if status not in {"spooled", "failed", "uncertain"}:
            raise ValueError(f"status inválido: {status}")
        ack = {
            **self._metadata(),
            "lease_token": lease_token,
            "payload_sha256": payload_sha256,
            "status": status,
            "spooler_job_id": str(spooler_job_id)[:160],
            "detail": " ".join(str(detail).split())[:240],
        }
        path = RELAY_ACK_PATH.format(job_ref=urllib.parse.quote(job_ref, safe=""))
        status, _ = self.post(self.config, path, ack)
        if status < 200 or status >= 300:
            raise RelayTransportError(f"ACK recebeu HTTP {status}")

    @staticmethod
    def _ack_status(entry: RelayJournalEntry) -> str:
        return "spooled" if entry.state == "submitted_to_spooler" else entry.state

    def _ack_entry(self, entry: RelayJournalEntry) -> None:
        self._ack(
            job_ref=entry.job_ref,
            lease_token=entry.lease_token,
            payload_sha256=entry.payload_sha256,
            status=self._ack_status(entry),
            spooler_job_id=entry.spooler_job_id,
            detail=entry.detail,
        )
        # Se cair depois de o servidor aceitar e antes desta escrita, o próximo
        # boot manda o mesmo ACK; o digest do backend torna isso idempotente.
        self.journal.mark_acknowledged(entry.job_ref)

    def poll_once(self) -> bool:
        pending = self.journal.pending_acknowledgements()
        if pending:
            # Confirmações duráveis vêm antes de trabalho novo. Assim ACK
            # perdido/restart não dependem de o servidor reemitir o lease bruto.
            for entry in pending:
                self._ack_entry(entry)
            return True

        now = time.monotonic()
        if now >= self._next_health_probe:
            probe = probe_queue(self.config.queue)
            self.health = "ready" if probe.get("ok") else "unavailable"
            self._next_health_probe = now + 30.0
        claim = self._metadata()
        status, response = self.post(self.config, RELAY_CLAIM_PATH, claim)
        if status == 204 or response is None:
            return False
        if status != 200:
            raise RelayTransportError(f"claim recebeu HTTP {status}")
        if "job" in response:
            if response["job"] is None:
                return False
            raw_job = response["job"]
        else:
            raw_job = response
        try:
            job = RelayJob.from_claim(raw_job)
        except RelayInvalidJob as exc:
            # Só é possível encerrar um poison job quando há os três vínculos
            # íntegros exigidos pelo ACK; sem eles, não inventamos identidade.
            if exc.job_ref and exc.payload_sha256 and exc.lease_token and exc.attempt:
                rejected = self.journal.record_rejected(
                    job_ref=exc.job_ref,
                    payload_sha256=exc.payload_sha256,
                    lease_token=exc.lease_token,
                    attempt=exc.attempt,
                    detail=str(exc),
                )
                self._ack_entry(rejected)
                return True
            raise

        entry = self.journal.record_claimed(job)
        if entry.state in {"submitted_to_spooler", "failed", "uncertain"}:
            # ACK perdido/redelivery: repete somente o ACK, nunca o papel.
            self._ack_entry(entry)
            return True
        if entry.state == "spooling":
            self.journal.set_result(
                job.job_ref,
                "uncertain",
                detail="entrega anterior ficou interrompida durante o spool",
            )
            uncertain = self.journal.get(job.job_ref)
            assert uncertain is not None
            self._ack_entry(uncertain)
            return True
        if entry.state != "claimed" or not self.journal.begin_spooling(job.job_ref):
            latest = self.journal.get(job.job_ref)
            if latest and latest.state in {"submitted_to_spooler", "failed", "uncertain"}:
                self._ack_entry(latest)
                return True
            raise RelayError("transição concorrente inesperada no journal")

        # O estado `spooling` está em disco ANTES de tocar no spooler. Se o
        # processo morrer daqui em diante, o próximo boot converte para
        # `uncertain` e jamais reimprime automaticamente.
        try:
            spooler_job_id = self.spool(job.payload, queue=self.config.queue, title=job.title)
        except SpoolerUncertainError as exc:
            self.journal.set_result(job.job_ref, "uncertain", detail=str(exc))
        except SpoolerError as exc:
            self.journal.set_result(job.job_ref, "failed", detail=str(exc))
        else:
            self.journal.set_result(
                job.job_ref,
                "submitted_to_spooler",
                # CUPS/Windows confirmaram aceitação mesmo se sua saída não
                # trouxe um identificador analisável. O backend exige um valor
                # para distinguir ACK spooled de confirmação vazia.
                spooler_job_id=spooler_job_id or "accepted-no-id",
            )
        final = self.journal.get(job.job_ref)
        assert final is not None
        self._ack_entry(final)
        return True

    def run(self, stop: threading.Event, *, status: RelayStatus | None = None) -> None:
        # ``status`` só existe para as impressoras extras (vai para o /health);
        # a do balcão roda sem ele, exatamente como sempre rodou.
        backoff = 1.0
        while not stop.is_set():
            try:
                processed = self.poll_once()
            except (RelayError, OSError, sqlite3.Error, ValueError) as exc:
                if status is None:
                    logger.warning("relay indisponível: %s", exc)
                else:
                    logger.warning("relay [%s] indisponível: %s", status.ref, exc)
                    status.failed(str(exc), queue_health=self.health)
                stop.wait(backoff)
                backoff = min(backoff * 2, 60.0)
                continue
            backoff = 1.0
            if status is not None:
                status.succeeded(queue_health=self.health)
            stop.wait(0.25 if processed else self.config.relay_poll_seconds)


def _relay_thread_main(
    config: AgentConfig,
    stop: threading.Event,
    *,
    journal_path: Path | None = None,
    atualizador: Atualizador | None = None,
) -> None:
    """Inicializa/reabre o journal sem deixar uma falha derrubar a loopback."""
    backoff = 1.0
    path = JOURNAL_PATH if journal_path is None else journal_path
    while not stop.is_set():
        try:
            journal = RelayJournal(path)
        except (OSError, sqlite3.Error) as exc:
            logger.error("relay sem journal disponível: %s", exc)
            stop.wait(backoff)
            backoff = min(backoff * 2, 60.0)
            continue
        RelayWorker(config, journal=journal, atualizador=atualizador).run(stop)
        return


class RelayStatus:
    """O que a thread de UMA impressora extra sabe dela mesma, para o /health.

    O /health lê daqui em vez de sondar a fila na hora: assim uma impressora
    extra lenta ou desligada nunca atrasa a resposta que o PDV espera da
    impressora do balcão.
    """

    def __init__(self, ref: str) -> None:
        self.ref = ref
        self._lock = threading.Lock()
        self._state = "starting"
        self._detail = ""
        self._queue_health = "unknown"
        self._last_ok: float | None = None

    def succeeded(self, *, queue_health: str) -> None:
        with self._lock:
            self._state = "ok"
            self._detail = ""
            self._queue_health = queue_health
            self._last_ok = time.monotonic()

    def failed(self, detail: str, *, queue_health: str = "") -> None:
        with self._lock:
            self._state = "error"
            self._detail = " ".join(str(detail).split())[:240]
            if queue_health:
                self._queue_health = queue_health

    def stopped(self) -> None:
        with self._lock:
            self._state = "stopped"

    def snapshot(self) -> dict:
        with self._lock:
            last_ok = None if self._last_ok is None else round(time.monotonic() - self._last_ok, 1)
            return {
                "state": self._state,
                "detail": self._detail,
                "queue_health": self._queue_health,
                "seconds_since_ok": last_ok,
            }


def _extra_relay_thread_main(
    printer: ExtraPrinter,
    stop: threading.Event,
    status: RelayStatus,
    *,
    journal_path: Path | None = None,
    post=None,
    spool=None,
) -> None:
    """Relay de UMA impressora extra, com o próprio diário e o próprio backoff.

    Tudo o que acontece aqui fica aqui: exceção de qualquer tipo é registrada,
    espera e recomeça — nunca sobe para a thread da impressora do balcão nem
    para a porta local. Uma cozinha sem papel não pode calar o recibo.
    """
    path = journal_path_for(printer.ref) if journal_path is None else journal_path
    options = {}
    if post is not None:
        options["post"] = post
    if spool is not None:
        options["spool"] = spool
    backoff = 1.0
    while not stop.is_set():
        try:
            journal = RelayJournal(path)
            RelayWorker(printer, journal=journal, **options).run(stop, status=status)
        except Exception as exc:  # noqa: BLE001 — isolamento de falha é o ponto
            logger.exception("relay [%s] parou por erro inesperado; recomeçando", printer.ref)
            status.failed(f"erro inesperado: {type(exc).__name__}: {exc}")
            stop.wait(backoff)
            backoff = min(backoff * 2, 60.0)
            continue
        break
    status.stopped()


# ── Atualização sozinha (#5618): o build que o servidor espera, com volta ──
# ao anterior em cada passo que pode dar errado, e nada calado.


def _relay_http_get(config, path: str, *, limit: int, timeout: float = 30.0) -> bytes:
    """GET autenticado pela credencial do relay; erro nunca ecoa corpo ou credencial."""
    request = urllib.request.Request(
        config.server_url + path,
        headers={
            "Authorization": f"Bearer {config.relay_token}",
            "User-Agent": f"nelson-counter-agent/{VERSION} ({build_id()})",
        },
        method="GET",
    )
    try:
        opener = urllib.request.build_opener(_NoRelayRedirect())
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        raise RelayTransportError(f"servidor respondeu HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RelayTransportError("não foi possível alcançar o servidor do relay") from exc
    if len(raw) > limit:
        raise RelayTransportError("resposta do servidor grande demais")
    return raw


def _agora_iso_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


#: O processo em prova leva o build dele aqui: no boot, não confunde a prova com uma troca interrompida.
_EM_PROVA = "COUNTER_AGENT_EM_PROVA"


def _subir_o_build(alvo: Path, saida: Path, build: str) -> subprocess.Popen:
    """Sobe o arquivo trocado com os mesmos argumentos deste processo (no Windows, solto dele)."""
    flags = 0
    if IS_WINDOWS:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
        )
    with saida.open("wb") as erros:
        return subprocess.Popen(
            [sys.executable, str(alvo), *sys.argv[1:]],
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=erros,
            close_fds=True,
            env={**os.environ, _EM_PROVA: build},
        )


def _build_na_porta(host: str, port: int) -> str:
    """O carimbo que o /health da porta do agente responde agora ("" se ninguém responde)."""
    netloc = f"[{host}]" if ":" in host else host
    try:
        with urllib.request.urlopen(f"http://{netloc}:{port}/health", timeout=3) as response:
            data = json.loads(response.read(64 * 1024).decode("utf-8"))
    except (OSError, ValueError):  # silêncio-deliberado: ninguém respondendo é o que o prazo mede
        return ""
    return str(data.get("build") or "") if isinstance(data, dict) else ""


class Atualizador:
    """O agente se mantém no build que o servidor espera, sem ninguém no balcão."""

    def __init__(
        self,
        config: AgentConfig,
        *,
        alvo: Path | None = None,
        estado: Path | None = None,
        get=_relay_http_get,
        subir=_subir_o_build,
        build_na_porta=_build_na_porta,
        prazo: float = UPDATE_TRIAL_SECONDS,
    ) -> None:
        self.config = config
        self.alvo = Path(__file__).resolve() if alvo is None else Path(alvo)
        self.estado_path = UPDATE_STATE_PATH if estado is None else Path(estado)
        self.get = get
        self.subir = subir
        self.build_na_porta = build_na_porta
        self.prazo = prazo
        self.pedido = False
        #: Este processo, no boot, pôs o anterior de volta no disco: quem chama reexecuta antes de servir.
        self.voltou_ao_anterior = False
        self._lock = threading.Lock()
        self._pronto: tuple[str, bytes] | None = None
        #: A rota de release respondeu NESTE processo: só então a telemetria leva ``update``.
        self._servidor_respondeu = False
        self._aceita: frozenset[str] = frozenset()  # campos novos da telemetria que o servidor disse aceitar
        tentativa = self._ler().get("last_attempt") or {}
        if tentativa.get("result") == "trying" and os.environ.get(_EM_PROVA) != tentativa.get("to_build"):
            # Quem trocava morreu antes da prova: o anterior volta. O processo em prova não mexe.
            self._morreu_na_troca(tentativa)

    def _morreu_na_troca(self, tentativa: dict) -> None:
        de, para = tentativa.get("from_build", ""), tentativa.get("to_build", "")
        anterior = self.alvo.with_name(self.alvo.name + ".bak")
        motivo = "morreu durante a troca"
        if anterior.exists() and self._no_disco() != de:
            try:
                os.replace(anterior, self.alvo)
                self.voltou_ao_anterior = True
            except OSError as exc:
                motivo += f"; e não consegui pôr o anterior de volta ({exc.__class__.__name__})"
        elif self._no_disco() != de:
            motivo += "; e não havia o anterior para pôr de volta"
        self._tentou(de, para, "failed", motivo)

    def _ler(self) -> dict:
        """O estado gravado: a verdade no boot e em cada leitura, nunca a memória."""
        try:
            estado = json.loads(self.estado_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # silêncio-deliberado: sem arquivo é agente que nunca tentou se atualizar
            return {}
        return estado if isinstance(estado, dict) else {}

    # -- o que o /health e o servidor leem --------------------------------

    def snapshot(self) -> dict:
        with self._lock:
            estado = self._ler()
        return {
            "running": build_id(),
            "expected": str(estado.get("expected") or ""),
            "checked_at": str(estado.get("checked_at") or ""),
            "last_attempt": dict(estado.get("last_attempt") or {}),
        }

    def _no_disco(self) -> str:
        """O carimbo do arquivo que o próximo início do agente roda (o mesmo cálculo do ``build_id``)."""
        try:
            return hashlib.sha256(self.alvo.read_bytes()).hexdigest()[:8]
        except OSError:
            return "desconhecido"

    def conhece_o_servidor(self) -> bool:
        """A release foi lida NESTE processo (não do arquivo: o servidor antigo recusa ``update``)."""
        return self._servidor_respondeu

    def servidor_aceita(self, campo: str) -> bool:
        """O servidor disse, na última release lida, que aceita este campo da telemetria."""
        return self._servidor_respondeu and campo in self._aceita

    def _gravar(self, **mudou) -> None:
        with self._lock:
            estado = {**self._ler(), **mudou}  # sobre o gravado: o outro processo pode ter escrito
            try:
                _write_private_json(self.estado_path, estado)
            except OSError as exc:
                logger.warning("atualização: não consegui gravar o estado (%s)", exc)

    def _tentou(self, de: str, para: str, resultado: str, motivo: str = "") -> None:
        tentativa = {
            "from_build": de,
            "to_build": para,
            "result": resultado,
            "reason": " ".join(str(motivo).split())[:240],
            "at": _agora_iso_utc(),
        }
        self._gravar(last_attempt=tentativa)
        nivel = logging.INFO if resultado in {"ok", "trying"} else logging.ERROR
        logger.log(nivel, "atualização %s -> %s: %s %s", tentativa["from_build"], para, resultado, tentativa["reason"])

    # -- passo 1: perguntar e baixar, sem tocar no que está rodando -------

    def verificar(self) -> bool:
        """Há um build novo baixado e conferido, pronto para subir?"""
        self._servidor_respondeu = False  # um 404 ou erro daqui para baixo zera
        bruto = self.get(self.config, RELAY_RELEASE_PATH, limit=4096)
        try:
            release = json.loads(bruto.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RelayTransportError("o servidor não disse o build esperado") from exc
        if not isinstance(release, dict):
            raise RelayTransportError("o servidor não disse o build esperado")
        self._servidor_respondeu = True
        aceita = release.get("accepts")
        self._aceita = frozenset(c for c in aceita if isinstance(c, str)) if isinstance(aceita, list) else frozenset()
        esperado = str(release.get("build") or "")
        sha256 = str(release.get("sha256") or "").lower()
        tamanho = release.get("size")
        self._gravar(expected=esperado, checked_at=_agora_iso_utc())
        if not esperado or esperado == self._no_disco():
            self._pronto = None
            return False
        if self._pronto is not None and self._pronto[0] == esperado:
            return True
        ultima = self._ler().get("last_attempt") or {}
        if ultima.get("to_build") == esperado and ultima.get("result") == "failed":
            try:
                quando = calendar.timegm(time.strptime(str(ultima.get("at") or ""), "%Y-%m-%dT%H:%M:%SZ"))
            except ValueError:  # silêncio-deliberado: hora ilegível não segura a nova tentativa
                quando = 0
            if time.time() - quando < UPDATE_RETRY_SECONDS:
                return False  # a janela vem do gravado: reiniciar o agente não a zera
        if not isinstance(tamanho, int) or not 0 < tamanho <= MAX_AGENT_SOURCE_BYTES or len(sha256) != 64:
            self._tentou(self._no_disco(), esperado, "failed", "o servidor não disse o tamanho e o sha256 do arquivo")
            return False
        fonte = self.get(self.config, RELAY_RELEASE_SOURCE_PATH, limit=MAX_AGENT_SOURCE_BYTES)
        digest = hashlib.sha256(fonte).hexdigest()
        if len(fonte) != tamanho or not hmac.compare_digest(digest, sha256) or digest[:8] != esperado:
            self._tentou(self._no_disco(), esperado, "failed", "o arquivo baixado não confere com o sha256 do servidor")
            return False
        try:
            compile(fonte, str(self.alvo), "exec")
        except (SyntaxError, ValueError) as exc:
            self._tentou(self._no_disco(), esperado, "failed", f"o arquivo baixado não compila ({exc.__class__.__name__})")
            return False
        self._pronto = (esperado, fonte)
        return True

    # -- passo 2: trocar e provar, com a porta livre ----------------------

    def trocar_e_provar(self) -> subprocess.Popen | None:
        """O processo novo, já respondendo com o próprio carimbo, ou ``None`` com o anterior de volta."""
        self.pedido = False
        if self._pronto is None:
            return None
        esperado, fonte = self._pronto
        self._pronto = None
        de = self._no_disco()  # antes da troca: depois dela, o disco já diz o novo
        novo = self.alvo.with_name(self.alvo.name + ".new")
        anterior = self.alvo.with_name(self.alvo.name + ".bak")
        saida = self.estado_path.with_name("atualizacao-subida.log")
        try:
            novo.write_bytes(fonte)
            shutil.copy2(self.alvo, anterior)
            os.replace(novo, self.alvo)
        except OSError as exc:
            _rm(novo)
            self._tentou(de, esperado, "failed", f"não consegui trocar o arquivo ({exc.__class__.__name__})")
            return None
        self._tentou(de, esperado, "trying")
        motivo, filho = "", None
        try:
            filho = self.subir(self.alvo, saida, esperado)
        except OSError as exc:
            motivo = f"o build novo não subiu ({exc.__class__.__name__})"
        fim = time.monotonic() + self.prazo
        while filho is not None and not motivo:
            if self.build_na_porta(self.config.host, self.config.port) == esperado:
                self._tentou(de, esperado, "ok")
                return filho
            if filho.poll() is not None:
                motivo = f"o build novo saiu ao subir (código {filho.returncode})"
            elif time.monotonic() >= fim:
                motivo = f"o build novo não respondeu no /health em {self.prazo:g} s"
            else:
                time.sleep(0.25)
        if filho is not None and filho.poll() is None:
            filho.kill()
            filho.wait(timeout=10)
        try:
            ultima = [linha for linha in saida.read_text(encoding="utf-8", errors="replace").splitlines() if linha.strip()]
        except OSError:  # silêncio-deliberado: sem a saída do build novo, o motivo é o do prazo
            ultima = []
        if ultima:
            motivo = f"{motivo}: {ultima[-1].strip()}"
        try:
            os.replace(anterior, self.alvo)
        except OSError as exc:
            motivo = f"{motivo}; e não consegui pôr o anterior de volta ({exc.__class__.__name__})"
        self._tentou(de, esperado, "failed", motivo)
        return None


def _trabalho_em_andamento(*journals: Path) -> bool:
    """Algum trabalho do relay ainda entre a posse e o spooler? Lido sem tocar no diário."""
    for path in journals:
        if not path.exists():
            continue
        try:
            with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) as db:
                (aberto,) = db.execute(
                    "SELECT COUNT(*) FROM print_jobs WHERE state IN ('claimed', 'spooling')"
                ).fetchone()
        except sqlite3.Error:  # silêncio-deliberado: diário que não abre conta como ocupado
            return True
        if aberto:
            return True
    return False


def _vigia_da_versao(atualizador: Atualizador, httpd, stop: threading.Event, ocupado, *, espera: float = 60.0) -> None:
    """Pergunta o build esperado de tempos em tempos e, com o balcão livre, para a porta para trocar."""
    while not stop.wait(espera):
        espera = UPDATE_CHECK_SECONDS
        try:
            if not atualizador.verificar():
                continue
        except (RelayError, OSError) as exc:
            logger.warning("atualização: não deu para perguntar o build esperado (%s)", exc)
            continue
        except Exception:  # noqa: BLE001 — a vigia não pode morrer calada: o motivo vai ao log e ela segue
            logger.exception("atualização: erro inesperado ao conferir o build esperado")
            continue
        if ocupado():
            espera = 30.0  # o build novo já está baixado: tenta de novo logo que o balcão ficar livre
            continue
        atualizador.pedido = True
        httpd.shutdown()
        return


class OrigensDoServidor:
    """As origens que o servidor autoriza para este balcão, somadas às do ``agent.json`` (#5602).

    Quando o endereço do sistema muda, o balcão instalado antes passava a recusar o PDV, e só
    uma visita resolvia (HELP-0001). Com o relay ligado, o agente relê a lista do servidor a
    cada minuto, pela credencial do relay, e a guarda só na memória: o ``agent.json`` não muda e
    as origens dele seguem valendo. Falha ao reler mantém a última lista boa; a que o servidor
    deixou de dizer sai na leitura seguinte. Só origem web bem formada entra, até 32. O token
    continua sendo a tranca de cada pedido; a origem é a segunda.
    """

    def __init__(self, config, *, get=_relay_http_get) -> None:
        self.config = config
        self.get = get
        self._lock = threading.Lock()
        self._origens: tuple[str, ...] = ()

    def atual(self) -> tuple[str, ...]:
        with self._lock:
            return self._origens

    def reler(self) -> tuple[str, ...]:
        bruto = self.get(self.config, RELAY_ORIGINS_PATH, limit=64 * 1024)
        try:
            lista = json.loads(bruto.decode("utf-8")).get("allowed_origins")
        except (UnicodeDecodeError, ValueError, AttributeError) as exc:
            raise RelayTransportError("o servidor não disse as origens autorizadas") from exc
        if not isinstance(lista, list):
            raise RelayTransportError("o servidor não disse as origens autorizadas")
        origens = tuple(dict.fromkeys(o for o in map(_origem_normalizada, lista) if o))[:MAX_SERVER_ORIGINS]
        with self._lock:
            mudou, self._origens = origens != self._origens, origens
        if mudou:
            logger.info("origens autorizadas pelo servidor: %s", ", ".join(origens) or "nenhuma")
        return origens


def _vigia_das_origens(origens: OrigensDoServidor, stop: threading.Event, *, espera: float = 0.0) -> None:
    """Relê as origens do servidor a cada minuto, enquanto o agente serve."""
    while not stop.wait(espera):
        espera = ORIGINS_CHECK_SECONDS
        try:
            origens.reler()
        except (RelayError, OSError) as exc:
            logger.warning("origens do servidor: não deu para reler (%s); segue a última lista", exc)
        except Exception:  # noqa: BLE001 — a vigia não pode morrer calada: o motivo vai ao log e ela segue
            logger.exception("origens do servidor: erro inesperado ao reler")


# ── HTTP ──────────────────────────────────────────────────────────────────


class CounterAgentHandler(BaseHTTPRequestHandler):
    server_version = f"nelson-counter-agent/{VERSION}"
    config: AgentConfig  # injetado pelo serve()
    #: Estado vivo das impressoras extras, por ``ref`` (injetado pelo serve()).
    extra_status: dict[str, RelayStatus] = {}
    #: A leitura com a gaveta fechada, entre os dois tempos da medição pela tela.
    gaveta_fechada: dict[int, int] | None = None
    #: O motivo do leitor quando o pino não trouxe byte válido com a gaveta fechada (#5700).
    motivo_da_fechada: str = ""
    #: A medição sozinha, a cada abertura pelo sistema (DEV-2026-1493): a última
    #: medida vista, quantas leituras seguidas ficaram sem resposta e quantas
    #: aberturas não mudaram nada no sensor.
    medida_vista: dict | None = None
    leituras_sem_resposta: int = 0
    aberturas_sem_mudanca: int = 0
    #: Quem lê o pino, criado no primeiro uso.
    sensor: SensorDaGaveta | None = None
    #: Quem mantém o agente no build esperado (só com o relay ligado).
    atualizador: Atualizador | None = None
    #: As origens que o servidor autoriza, além das do ``agent.json`` (só com o relay ligado).
    origens_do_servidor: OrigensDoServidor | None = None
    #: Pedidos do navegador em andamento: a troca de build espera por eles.
    em_andamento: int = 0
    _em_andamento_lock = threading.Lock()

    protocol_version = "HTTP/1.1"

    # -- plumbing ------------------------------------------------------

    def _origin(self) -> str:
        return self.headers.get("Origin") or ""

    def _permitida(self, origin: str) -> bool:
        """A origem está no ``agent.json`` ou na lista que o servidor autoriza agora."""
        if self.config.allows(origin):
            return True
        return self.origens_do_servidor is not None and origin.rstrip("/") in self.origens_do_servidor.atual()

    def _cors_headers(self) -> None:
        origin = self._origin()
        if origin and self._permitida(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    def _reply(self, status: int, payload: dict) -> None:
        # Toda recusa diz o que aconteceu em ``detail`` (o contrato de erro da casa),
        # com a mesma frase do ``error`` que as telas antigas leem.
        if payload.get("error") and "detail" not in payload:
            payload = {**payload, "detail": payload["error"]}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        # Um comprovante em base64 já passa de 8 KB, e a DANFE passa mais. O
        # teto continua existindo para o agente não virar despejo de memória.
        if length > MAX_HTTP_BODY_BYTES:
            raise ValueError("corpo grande demais")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("corpo não é JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("corpo deve ser um objeto JSON")
        return data

    def _authorized(self, data: dict) -> bool:
        # CORS não segura request com efeito colateral: um POST simples CHEGA
        # aqui mesmo com a resposta bloqueada pelo navegador. Quem protege a
        # gaveta é o token; a origem é a segunda tranca.
        token = str(data.get("token") or "")
        return hmac.compare_digest(token, self.config.token)

    # -- rotas ---------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors_headers()
        # Inerte no Chrome de hoje (medido: o preflight nem pede). É a linha que
        # nos poupa uma visita ao balcão se o PNA voltar a ser cobrado.
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        rota = self.path.split("?")[0]
        if rota == "/drawer":
            return self._reply(200, self._estado_da_gaveta())
        if rota != "/health":
            self._reply(404, {"ok": False, "error": "rota desconhecida"})
            return
        probe = probe_queue(self.config.queue)
        self._reply(
            200,
            {
                **probe,
                "queue": self.config.queue,
                "version": VERSION,
                "build": build_id(),
                # As pontas do token QUE ESTE PROCESSO ESTÁ USANDO.
                #
                # ⚠️ É a única forma de saber isso. O `build` é o sha256 do
                # `.py`, e reinstalar por cima troca o `agent.json` SEM tocar no
                # `.py` — então o build continua idêntico enquanto o processo
                # vivo segue com o token velho carregado na memória. O
                # `--doctor` lia o token do ARQUIVO e dizia "tudo certo"; quem
                # responde ao navegador é este processo, e ninguém perguntava a
                # ele. O PDV levava 401 "token inválido" sem nenhum diagnóstico
                # capaz de apontar por quê.
                #
                # Só as pontas, e o endpoint é loopback: 8 de 43 caracteres não
                # permitem forjar nada, e sem isto não há como comparar.
                "token_hint": _mascarar(self.config.token),
                # A trava da gaveta esta ARMADA nesta estacao? Só o agente sabe:
                # a medicao vive no `agent.json` do balcao, e o Django nunca
                # alcanca a loopback. Sem esta linha, "a trava esta ligada?" so
                # tinha resposta indo ate o balcao rodar `--doctor`.
                "drawer_lock": {
                    # Armada tem uma definição só (`trava_armada`), a mesma do `/drawer`.
                    "calibrated": self.config.trava_armada,
                    "query": int((self.config.drawer_status or {}).get("query") or 0),
                    # A medição sozinha: o sensor não responde, ou a gaveta abriu
                    # pelo sistema e ele não mudou. O PDV diz isso na venda.
                    "unreadable": self.leituras_sem_resposta >= _LEITURAS_ATE_DESISTIR,
                    "unchanged": self.aberturas_sem_mudanca,
                    **self._prova_da_trava(),
                },
                "relay": {"enabled": self.config.relay_enabled},
                # As origens que o servidor autoriza agora, somadas às do agent.json (#5602).
                "server_origins": list(self.origens_do_servidor.atual()) if self.origens_do_servidor else [],
                # O build rodando, o que o servidor espera e a última tentativa de troca (#5618).
                "update": (
                    {"enabled": True, **self.atualizador.snapshot()}
                    if self.atualizador is not None
                    else {"enabled": False, "running": build_id(), "expected": "", "checked_at": "", "last_attempt": {}}
                ),
                # O início automático que está de pé, conferido no boot (#5735): task, startup ou none.
                "autostart": dict(INICIO_AUTOMATICO) or {"mode": "", "reason": "", "checked_at": ""},
                # Chave nova e aditiva: os campos acima continuam falando só da
                # impressora do balcão, como sempre falaram.
                "extra_printers": self._extra_printers_health(),
            },
        )

    def _extra_printers_health(self) -> list[dict]:
        """Uma linha por impressora extra, lida do estado da thread dela.

        Não sonda a fila aqui: a thread já sonda a cada 30 s, e sondar de novo
        faria uma impressora de rede lenta atrasar o /health do balcão.
        """
        linhas = []
        for printer in self.config.extra_printers:
            status = self.extra_status.get(printer.ref)
            relay = status.snapshot() if status is not None else {"state": "not_started"}
            linhas.append(
                {
                    "ref": printer.ref,
                    "queue": printer.queue,
                    "station_ref": printer.station_ref,
                    "ok": relay.get("state") == "ok" and relay.get("queue_health") == "ready",
                    "relay": relay,
                }
            )
        # As recusadas na leitura também aparecem: sem esta linha, uma cozinha
        # que nunca imprime pareceria só "sem trabalho".
        for invalida in self.config.invalid_extra_printers:
            linhas.append({**invalida, "ok": False})
        return linhas

    def _estado_da_gaveta(self) -> dict:
        """A gaveta esta aberta agora? `known: false` quando nao da para saber.

        Sem token de proposito: e leitura, nao efeito. Exigir token aqui
        obrigaria a tela a mandar o segredo num GET a cada poucos segundos, e
        segredo em URL/log e pior que a informacao "a gaveta esta aberta".
        """
        cfg = self.config.drawer_status or {}
        if not cfg:
            # Nunca mediu: a trava simplesmente nao existe neste balcao, e isso
            # e um fato de instalacao, nao uma falha. `calibrated: false` diz ao
            # PDV para ficar quieto.
            return {
                "known": False,
                "calibrated": False,
                "reason": "esta estacao nunca mediu a gaveta. Rode --drawer-status.",
            }
        # ⚠️ Daqui para baixo a estacao JA MEDIU. Todo `known: false` deste
        # ponto em diante e REGRESSAO — o sensor respondia e parou de responder
        # (cabo da gaveta fora, impressora trocada, porta ocupada). O PDV
        # continua sem travar, mas precisa saber a diferenca entre "aqui nunca
        # teve trava" e "a trava tinha e sumiu": a segunda e a fuga mais barata
        # que existe contra a trava, e ela nao pode ser silenciosa.
        if not self.config.trava_armada:  # a medição gravada não é do pino: não está armada
            return {"known": False, "calibrated": False, "reason": _MEDIDA_ANTIGA}
        if _vale(cfg, "contradicted_at"):
            return {"known": False, "calibrated": True, "contradicted": True, "reason": _TRAVA_DESMENTIDA}
        # Na hora, da última leitura boa; sem leitura recente, pede uma e espera menos que a tela.
        sensor = type(self)._o_sensor()
        boa, ultima = sensor.olhar()
        if _idade(boa) > _IDADE_MAXIMA_DA_LEITURA:
            sensor.novas(time.monotonic(), time.monotonic() + _ESPERA_DE_LEITURA_NOVA)
            boa, ultima = sensor.olhar()
        idade = {"age_ms": int(_idade(boa) * 1000)} if boa else {}
        if _idade(boa) <= _IDADE_MAXIMA_DA_LEITURA:
            aberta = self.config.estado_da_gaveta(boa.byte)
            return {"known": True, "calibrated": True, "open": aberta, "raw": f"0x{boa.byte:02x}", **idade}
        motivo = ultima.motivo if ultima and ultima.byte is None else "o sensor da gaveta nao respondeu a tempo"
        return {"known": False, "calibrated": True, "reason": motivo, **idade}

    @classmethod
    def _o_sensor(cls) -> SensorDaGaveta:
        with _CRIANDO_O_SENSOR:
            if cls.__dict__.get("sensor") is None:
                cls.sensor = SensorDaGaveta(lambda: cls.config)
            return cls.sensor

    def _prova_da_trava(self) -> dict:
        """O que o `/health` acrescenta à trava: a medição é do pino, e a prova contínua."""
        cfg = self.config.drawer_status or {}
        boa = type(self)._o_sensor().olhar()[0] if self.config.trava_armada else None
        return {
            "pin_measured": self.config.trava_armada,
            "contradicted": _vale(cfg, "contradicted_at"),
            "contradicted_at": cfg.get("contradicted_at"),
            "contradictions": int(cfg.get("contradictions") or 0),
            "unproven": _vale(cfg, "unproven_at"),
            "unproven_at": cfg.get("unproven_at"),
            "unproven_count": int(cfg.get("unproven_count") or 0),
            "proved_at": cfg.get("proved_at"),
            "reading_age_ms": int(_idade(boa) * 1000) if boa else None,
        }

    def do_POST(self) -> None:  # noqa: N802
        cls = CounterAgentHandler
        with cls._em_andamento_lock:
            cls.em_andamento += 1
        try:
            self._post()
        finally:
            with cls._em_andamento_lock:
                cls.em_andamento -= 1

    def _post(self) -> None:
        rota = self.path.split("?")[0]
        if rota not in ("/kick", "/print", "/drawer/calibrate"):
            self._reply(404, {"ok": False, "error": "rota desconhecida"})
            return
        origin = self._origin()
        if origin and not self._permitida(origin):
            logger.warning("kick recusado: origem %s fora da allowlist", origin)
            self._reply(403, {"ok": False, "error": "origem não autorizada"})
            return
        try:
            data = self._read_json()
        except ValueError as exc:
            self._reply(400, {"ok": False, "error": str(exc)})
            return
        if not self._authorized(data):
            logger.warning("kick recusado: token inválido (origem %s)", origin or "-")
            self._reply(401, {"ok": False, "error": "token inválido"})
            return

        if rota == "/print":
            return self._do_print(data)
        if rota == "/drawer/calibrate":
            return self._medir_a_gaveta(data)

        pulse = data.get("pulse") or {}
        reason = str(data.get("reason") or "unspecified")[:60]
        try:
            payload = kick_bytes(
                pin=int(pulse.get("pin", 0)),
                on_ms=int(pulse.get("on_ms", 50)),
                off_ms=int(pulse.get("off_ms", 500)),
            )
        except (TypeError, ValueError) as exc:
            logger.warning("kick recusado: pulso inválido (%s)", exc)
            self._reply(400, {"ok": False, "error": str(exc)})
            return

        cfg = self.config.drawer_status or {}
        medir = not self.config.trava_armada or _vale(cfg, "contradicted_at")
        antes = self._antes_do_pulso() if medir else None
        try:
            job = send_raw(payload, queue=self.config.queue, title=f"gaveta:{reason}")
        except SpoolerError as exc:
            logger.error("kick FALHOU motivo=%s erro=%s", reason, exc)
            self._reply(502, {"ok": False, "error": str(exc), "queue": self.config.queue})
            return

        # A gaveta abrindo é evento de controle de caixa. O journald guarda a
        # verdade física do balcão; o servidor só sabe o que a tela mandou.
        logger.info("kick OK motivo=%s fila=%s job=%s", reason, self.config.queue, job or "-")
        pulso = time.monotonic()
        self._reply(200, {"ok": True, "queue": self.config.queue, "job_id": job})
        if self.config.trava_armada or antes is not None:
            threading.Thread(target=self._depois_do_pulso, args=(pulso, antes), name="mede-a-gaveta", daemon=True).start()

    # -- a trava se mede sozinha --------------------------------------------
    #
    # Quem abre a gaveta é o sistema, em toda venda em dinheiro e em todo "Abrir
    # para testar". Ler o sensor logo antes do pulso (fechada) e logo depois
    # (aberta) é a mesma medição do botão Medir, sem ninguém tocar em nada: a
    # trava é o padrão, não uma configuração (DEV-2026-1493). Duas aberturas que
    # concordam armam; uma só não, porque a gaveta podia estar aberta antes.

    def _antes_do_pulso(self) -> int | None:
        """O byte do sensor antes do pulso, se ainda falta medir; senão `None`.

        Sensor que não respondeu duas vezes seguidas não é lido: cada pergunta
        sem resposta atrasa o pulso, e a resposta já é conhecida ("não informa").
        """
        cls = type(self)
        if cls.leituras_sem_resposta >= _LEITURAS_ATE_DESISTIR:
            return None
        agora = time.monotonic()
        lidas = cls._o_sensor().novas(agora, agora + _PRAZO_ANTES_DO_PULSO)
        if not lidas or lidas[0].byte is None:
            cls.leituras_sem_resposta += 1
            motivo = lidas[0].motivo if lidas else f"sem resposta em {_PRAZO_ANTES_DO_PULSO:g} s"
            logger.warning("trava: o sensor da gaveta nao respondeu antes do pulso (%s)", motivo)
            return None
        return lidas[0].byte

    def _depois_do_pulso(self, pulso: float, antes: int | None) -> None:
        """Depois do salto da gaveta: a trava armada se prova; a que falta medir se mede."""
        cls = type(self)
        armada = cls.config.trava_armada
        desde = pulso + _ESPERA_DO_PULSO
        aberta = lambda leitura: cls.config.estado_da_gaveta(leitura.byte) is True  # noqa: E731
        lidas = cls._o_sensor().novas(desde, desde + _JANELA_DA_PROVA, aberta if armada else (lambda leitura: True))
        boas = [leitura.byte for leitura in lidas if leitura.byte is not None]
        with _MEDINDO_SOZINHO:
            if armada:
                self._julgar_a_prova(boas)
            if antes is None:
                return
            depois, motivo = (boas[0], "") if boas else (None, lidas[-1].motivo if lidas else "sem resposta")
            if depois is None:
                cls.leituras_sem_resposta += 1
                logger.warning("trava: o sensor da gaveta nao respondeu depois do pulso (%s)", motivo)
                return
            # Só uma abertura lida inteira (antes e depois) zera as falhas: o sensor
            # que responde antes e cala depois também não informa.
            cls.leituras_sem_resposta = 0
            medida = _medida_da_varredura({1: antes}, {1: depois})
            if medida is None:  # o pino da gaveta não mudou sozinho: isso não arma
                cls.aberturas_sem_mudanca += 1
                return
            if medida != cls.medida_vista:
                cls.medida_vista = medida
                return
            medida, gravou = _gravar_a_gaveta(medida, cls.config.drawer_status)
            if not gravou:
                logger.error("trava: medida pela abertura, mas nao consegui gravar no agent.json")
                return
            cls.config = replace(cls.config, drawer_status=medida)
            cls.medida_vista = None
            cls.aberturas_sem_mudanca = 0
            logger.info("trava armada sozinha: query=%s mask=0x%02x", medida["query"], medida["mask"])

    def _julgar_a_prova(self, boas: list[int]) -> None:
        """A gaveta abriu pelo sistema: o sensor tem de ler aberta. Se leu fechada, a trava mente."""
        cls = type(self)
        cfg = cls.config.drawer_status or {}
        if any(cls.config.estado_da_gaveta(byte) for byte in boas):
            # `proved_at` é desde quando a trava está provada: só grava quando muda.
            if _vale(cfg, "contradicted_at") or _vale(cfg, "unproven_at") or not cfg.get("proved_at"):
                self._gravar_a_trava({"proved_at": _agora_iso()})
            return
        # Sem leitura nenhuma é abertura sem prova (fato, não desmentido); leu fechada, a trava mente.
        fato = "contradicted_at" if boas else "unproven_at"
        contagem = "contradictions" if boas else "unproven_count"
        self._gravar_a_trava({fato: _agora_iso(), contagem: int(cfg.get(contagem) or 0) + 1})
        if not boas:
            logger.warning("trava: o sensor nao respondeu depois do pulso; a abertura ficou sem prova")
            return
        logger.error("trava DESMENTIDA: a gaveta abriu pelo sistema e o sensor leu fechada (0x%02x)", boas[-1])

    def _gravar_a_trava(self, mudou: dict) -> None:
        cls = type(self)
        cfg, gravou = _gravar_a_gaveta(mudou, cls.config.drawer_status)
        if not gravou:
            logger.error("trava: nao consegui gravar no agent.json; vale ate o agente reiniciar")
        cls.config = replace(cls.config, drawer_status=cfg)

    def _medir_a_gaveta(self, data: dict) -> None:
        """O `--drawer-status` pela tela do PDV: `closed`, a tela abre a gaveta, `open`.

        A medição só existia no terminal, fora da instalação, e nenhum balcão a
        fez: a trava ficou desligada sem ninguém saber (DEV-2026-1483). Lê pelo
        mesmo `_ler_estado` do `/drawer`; com token, porque grava; vale na hora.
        """
        motivos: list[str] = []
        do_pino: list[str] = []

        def ler(query: bytes) -> tuple[int | None, str]:
            byte, motivo = _ler_estado(self.config, query=query)
            if motivo:
                motivos.append(motivo)
                if query == _status_query(_PERGUNTA_DA_GAVETA):
                    do_pino.append(motivo)
            return byte, motivo

        cls = type(self)
        passo = str(data.get("step") or "")
        if passo == "closed":
            lidos = _varre_status(ler)
            cls.gaveta_fechada = lidos or None
            cls.motivo_da_fechada = do_pino[-1] if do_pino else ""
            if not lidos:
                motivo = motivos[-1] if motivos else "a impressora nao respondeu"
                return self._reply(200, {"ok": False, "readable": False, "reason": motivo})
            return self._reply(200, {"ok": True, "step": "closed"})
        if passo != "open":
            return self._reply(400, {"ok": False, "error": "step deve ser closed ou open"})
        fechada = cls.gaveta_fechada
        if not fechada:
            return self._reply(409, {"ok": False, "error": "meça primeiro com a gaveta fechada"})
        cls.gaveta_fechada = None
        aberta = _varre_status(ler)
        medida = _medida_da_varredura(fechada, aberta)
        if medida is None:
            f, a = fechada.get(_PERGUNTA_DA_GAVETA), aberta.get(_PERGUNTA_DA_GAVETA)
            motivo = "o pino da gaveta responde igual com a gaveta aberta e fechada"
            if f is None:  # sem leitura válida do pino com a gaveta fechada: o motivo é o do leitor dela
                motivo = f"com a gaveta fechada, {cls.motivo_da_fechada or 'o pino da gaveta nao respondeu'}"
            elif a is None:  # sem leitura válida na abertura: o motivo é o do leitor, não "igual"
                motivo = motivos[-1] if motivos else "a impressora nao respondeu"
            elif f is not None and f != a:
                motivo = (
                    f"mudou outra coisa da impressora, nao so o pino da gaveta (0x{f:02x} para 0x{a:02x}). "
                    "Meça de novo com a impressora parada."
                )
            return self._reply(200, {"ok": False, "readable": False, "reason": motivo})
        medida, gravou = _gravar_a_gaveta(medida, self.config.drawer_status)
        if not gravou:
            return self._reply(200, {"ok": False, "readable": True, "reason": "nao consegui gravar a medicao"})
        cls.leituras_sem_resposta = cls.aberturas_sem_mudanca = 0  # mediu na mão: o sensor voltou
        cls.config = replace(self.config, drawer_status=medida)
        logger.info("gaveta medida query=%s mask=0x%02x", medida["query"], medida["mask"])
        return self._reply(200, {"ok": True, "calibrated": True})

    def _do_print(self, data: dict) -> None:
        """Imprime bytes JÁ COMPOSTOS pelo servidor.

        O agente não sabe o que é sangria, nem leiaute, nem tabela de acento —
        ele é um cano. Quem compõe é o servidor, dono único do formato; se cada
        balcão compusesse, dois imprimiriam diferente e a DANFE (leiaute exigido
        por lei) teria de ser reimplementada em cada máquina.
        """
        titulo = " ".join(str(data.get("title") or "documento").split())[:60]
        try:
            payload = base64.b64decode(str(data.get("payload_b64") or ""), validate=True)
        except (binascii.Error, ValueError) as exc:
            logger.warning("impressao recusada: payload invalido (%s)", exc)
            self._reply(400, {"ok": False, "error": "payload_b64 inválido"})
            return
        if not payload:
            self._reply(400, {"ok": False, "error": "payload vazio"})
            return
        if len(payload) > MAX_PRINT_PAYLOAD_BYTES:
            self._reply(400, {"ok": False, "error": "payload excede 512 KiB"})
            return
        # Impressora com problema não recebe o trabalho: ele sairia sozinho depois,
        # quando alguém trocasse a bobina, e o "imprimir de novo" viraria duas vias.
        problema, responde = _problema_da_impressora(self.config)
        if problema:
            logger.error("impressao RECUSADA titulo=%s motivo=%s", titulo, problema)
            self._reply(409, {"ok": False, "error": problema, "queue": self.config.queue})
            return
        try:
            job = send_raw(payload, queue=self.config.queue, title=titulo)
        except SpoolerError as exc:
            logger.error("impressao FALHOU titulo=%s erro=%s", titulo, exc)
            self._reply(502, {"ok": False, "error": str(exc), "queue": self.config.queue})
            return
        papel, motivo = "unconfirmed", "a impressora não informa o estado nesta estação"
        if responde:
            saiu = _esperar_a_fila(self.config.queue, job)
            problema, responde = _problema_da_impressora(self.config)
            if problema or saiu is False:
                motivo = problema or "O trabalho ficou parado na fila. Confira se a impressora está ligada."
                logger.error("impressao NAO SAIU titulo=%s job=%s motivo=%s", titulo, job or "-", motivo)
                self._reply(502, {"ok": False, "error": motivo, "queue": self.config.queue, "job_id": job})
                return
            if responde and saiu:
                papel, motivo = "confirmed", ""
            elif responde:
                motivo = "o sistema não diz se o trabalho saiu da fila"
        logger.info("impressao OK titulo=%s bytes=%s job=%s papel=%s", titulo, len(payload), job or "-", papel)
        self._reply(
            200,
            {"ok": True, "queue": self.config.queue, "job_id": job, "paper": papel, "paper_reason": motivo},
        )

    def log_message(self, fmt: str, *args) -> None:
        logger.debug(fmt, *args)


def serve(config: AgentConfig) -> None:
    if IS_WINDOWS:
        INICIO_AUTOMATICO.update(_conferir_inicio_automatico())
    atualizador = Atualizador(config) if config.relay_enabled else None
    if atualizador is not None and atualizador.voltou_ao_anterior:
        return _reexecutar(atualizador.alvo)  # este processo é o build não provado: roda o anterior
    origens = OrigensDoServidor(config) if config.relay_enabled else None
    while True:
        desfecho = _servir(config, atualizador, origens)
        if desfecho == "fim":
            return
        if desfecho == "trocar":
            filho = atualizador.trocar_e_provar()
            if filho is not None:
                return _passar_a_vez(filho, atualizador.alvo)
            logger.warning("atualização: o build anterior volta a servir")


def _passar_a_vez(filho: subprocess.Popen, alvo: Path) -> None:
    """O novo provou o /health: no Windows ele segue solto; no Linux e no macOS (o serviço segue o PID) este reexecuta."""
    if IS_WINDOWS:
        logger.info("atualização: o build novo ficou com a porta; este processo sai")
        return
    filho.terminate()
    filho.wait(timeout=10)
    _reexecutar(alvo)


def _reexecutar(alvo: Path) -> None:
    """Este processo passa a rodar o arquivo do disco, com os mesmos argumentos."""
    logging.shutdown()
    os.execv(sys.executable, [sys.executable, str(alvo), *sys.argv[1:]])


def _servidor_exclusivo(server_class):
    """No Windows a porta é de um só (#5621): sem ``SO_REUSEADDR`` e com ``SO_EXCLUSIVEADDRUSE``. Os outros já recusam."""
    if not IS_WINDOWS:
        return server_class

    def server_bind(self):
        opcao = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if opcao is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, opcao, 1)
        server_class.server_bind(self)

    return type(f"Exclusivo{server_class.__name__}", (server_class,), {"allow_reuse_address": False, "server_bind": server_bind})


def _alguem_escuta(endereco) -> bool:
    try:
        with socket.create_connection(endereco[:2], timeout=1.0):
            return True
    except OSError:  # silêncio-deliberado: conexão recusada é exatamente "ninguém escuta"
        return False


def _ligar_a_porta(server_class, endereco, handler, *, prazo: float = 15.0):
    """Liga a porta, tentando por alguns segundos: depois de uma prova que falhou, o novo acabou de soltá-la.

    Ocupada até o fim do prazo: "porta ocupada" no log. Exclusividade recusada sem ninguém escutando: liga como antes.
    """
    exclusivo = _servidor_exclusivo(server_class)
    fim = time.monotonic() + prazo
    while True:
        try:
            return exclusivo(endereco, handler)
        except OSError as exc:
            erro = exc
        if exclusivo is not server_class and not _alguem_escuta(endereco):
            try:
                servidor = server_class(endereco, handler)
            except OSError as exc:
                erro = exc
            else:
                logger.warning("porta %s: a exclusividade não pegou sem ninguém escutando (%s); ligada como antes", endereco[1], erro)
                return servidor
        if time.monotonic() >= fim:
            logger.error("porta ocupada: a %s já é de %s (%s)", endereco[1], _quem_ocupa_a_porta(endereco[1]), erro)
            raise erro
        logger.warning("porta %s ainda ocupada (%s); tentando de novo", endereco[1], erro)
        time.sleep(0.5)


def _servir(config: AgentConfig, atualizador: Atualizador | None, origens: OrigensDoServidor | None = None) -> str:
    """Serve até o fim (``"fim"``) ou até o atualizador pedir a porta (``"trocar"`` ou ``"adiar"``)."""
    extra_status = {printer.ref: RelayStatus(printer.ref) for printer in config.extra_printers}
    handler = type(
        "BoundCounterAgentHandler",
        (CounterAgentHandler,),
        {"config": config, "extra_status": extra_status, "atualizador": atualizador, "origens_do_servidor": origens},
    )
    server_class = ThreadingHTTPServer
    if config.host == "::1":
        server_class = type(
            "IPv6ThreadingHTTPServer",
            (ThreadingHTTPServer,),
            {"address_family": socket.AF_INET6},
        )
    httpd = _ligar_a_porta(server_class, (config.host, config.port), handler)
    if config.trava_armada:
        handler._o_sensor().olhar()  # a primeira leitura já sai antes da primeira venda
    relay_stop = threading.Event()
    relay_thread: threading.Thread | None = None
    if config.relay_enabled:
        relay_thread = threading.Thread(
            target=_relay_thread_main,
            args=(config, relay_stop),
            kwargs={"atualizador": atualizador},
            name="print-relay",
            daemon=True,
        )
        relay_thread.start()
        logger.info(
            "relay de impressão ativo (servidor=%s estação=%s agente=%s)",
            config.server_url,
            config.station_ref,
            config.agent_id,
        )
    for invalida in config.invalid_extra_printers:
        logger.error(
            "impressora extra IGNORADA (%s): %s — a do balcão segue normal",
            f"ref={invalida['ref']}" if invalida.get("ref") else f"índice={invalida.get('index')}",
            invalida["detail"],
        )
    # Cada impressora extra ganha a sua thread, o seu diário e o seu backoff.
    # Elas sobem DEPOIS da do balcão e não participam de nada dela.
    extra_threads: list[threading.Thread] = []
    for printer in config.extra_printers:
        thread = threading.Thread(
            target=_extra_relay_thread_main,
            args=(printer, relay_stop, extra_status[printer.ref]),
            name=f"print-relay-{printer.ref}",
            daemon=True,
        )
        thread.start()
        extra_threads.append(thread)
        logger.info(
            "relay da impressora extra %s ativo (fila=%s estação=%s)",
            printer.ref,
            printer.queue,
            printer.station_ref,
        )
    journals = (JOURNAL_PATH, *(journal_path_for(printer.ref) for printer in config.extra_printers))

    def ocupado() -> bool:
        return CounterAgentHandler.em_andamento > 0 or _trabalho_em_andamento(*journals)

    if origens is not None:
        threading.Thread(target=_vigia_das_origens, args=(origens, relay_stop), name="origens", daemon=True).start()
    if atualizador is not None:
        threading.Thread(
            target=_vigia_da_versao,
            args=(atualizador, httpd, relay_stop, ocupado),
            name="atualizacao",
            daemon=True,
        ).start()
    logger.info(
        "agente do balcão ouvindo em http://%s:%s (fila=%s, origens=%s)",
        config.host,
        config.port,
        config.queue,
        ", ".join(config.allowed_origins) or "nenhuma origem web",
    )
    trocar = False
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("encerrando")
    finally:
        trocar = atualizador is not None and atualizador.pedido
        relay_stop.set()
        threads = ([relay_thread] if relay_thread is not None else []) + extra_threads
        for thread in threads:
            # Para trocar, o relay termina o que pegou (a posse e o spooler) antes de a porta mudar de dono.
            thread.join(timeout=15 if trocar else 2)
        httpd.server_close()
    if not trocar:
        return "fim"
    if any(thread.is_alive() for thread in threads) or ocupado():
        atualizador.pedido = False
        logger.warning("atualização adiada: o balcão ainda tinha trabalho em andamento")
        return "adiar"
    return "trocar"


# ── Instalação ────────────────────────────────────────────────────────────
#
# Mora AQUI, e não num script ao lado, porque um arquivo é o que uma pessoa
# consegue levar até o balcão por qualquer meio — pendrive, scp, ou colando num
# editor. Dois arquivos que precisam chegar juntos são uma chance a mais de
# chegar só um.

UNIT_PATH = Path.home() / ".config" / "systemd" / "user" / "nelson-pos-counter.service"
SERVICE_NAME = "nelson-pos-counter.service"
LAUNCH_AGENT_LABEL = "com.nelson.pos-counter"
LAUNCH_AGENT_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"
WINDOWS_TASK_NAME = "NelsonPosCounter"
WINDOWS_LAUNCHER_NAME = "nelson-pos-counter.cmd"

#: O serviço que o agente teve quando ainda era só da gaveta.
#:
#: ⚠️ Ele não é lembrança: numa máquina que já rodava o antigo, o serviço velho
#: continua de pé e SEGURA a porta 47811. O novo então não sobe, quem responde é
#: o código velho — que não conhece as rotas novas — e reinstalar não resolve,
#: porque reinstalar é exatamente o que não está pegando. Custou duas
#: reinstalações no balcão descobrir isso com o nome anterior do arquivo.
LEGACY_SERVICE_NAME = "nelson-pos-drawer.service"
LEGACY_UNIT_PATH = Path.home() / ".config" / "systemd" / "user" / LEGACY_SERVICE_NAME
LEGACY_LAUNCH_AGENT_LABEL = "com.nelson.pos-drawer"
LEGACY_LAUNCH_AGENT_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LEGACY_LAUNCH_AGENT_LABEL}.plist"
LEGACY_WINDOWS_TASK_NAME = "NelsonPosDrawer"
LEGACY_WINDOWS_LAUNCHER = "nelson-pos-drawer.cmd"

# Não existe default de origem, de propósito. A primeira versão cravava um
# domínio aqui e ele estava ERRADO — inventado, sem corresponder a nada no
# deployment. Uma constante inventada num arquivo que ninguém revisa vira 403 na
# gaveta, silencioso, no balcão. Quem sabe a origem é o Django
# (`SHOPMAN_POS_BASE_URL`), e o Admin já a coloca no comando de instalação.


def _unit_text(exec_path: Path) -> str:
    return f"""[Unit]
Description=Agente do balcão do PDV (Nelson)
After=cups.service

[Service]
Type=simple
ExecStart=/usr/bin/env python3 {exec_path}
Restart=always
RestartSec=3
# O balcão abre cedo e ninguém vai olhar journal: se cair, sobe de novo.

[Install]
WantedBy=default.target
"""


def _plist_text(exec_path: Path) -> str:
    """LaunchAgent do macOS — o equivalente da unit do systemd.

    `KeepAlive` faz o papel do `Restart=always`: o balcão abre cedo e ninguém
    vai conferir se o agente continua de pé.
    """
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LAUNCH_AGENT_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>{exec_path}</string>
    <string>--log-file</string>
    <string>{LOG_PATH}</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict>
</plist>
"""


def list_queues() -> list[str]:
    """Nomes de fila que este sistema conhece."""
    if IS_WINDOWS:
        return _list_queues_windows()
    return _list_queues_cups()


def _list_queues_cups() -> list[str]:
    lpstat = shutil.which("lpstat")
    if not lpstat:
        return []
    try:
        completed = subprocess.run([lpstat, "-a"], capture_output=True, timeout=10)
    except subprocess.TimeoutExpired:
        return []
    text = (completed.stdout or b"").decode("utf-8", "replace")
    return [line.split()[0] for line in text.splitlines() if line.strip()]


def _list_queues_windows() -> list[str]:
    """Impressoras instaladas, pelo mesmo winspool que manda o kick.

    Padrão de duas chamadas do EnumPrinters: a primeira só diz de quanta
    memória ele precisa, a segunda preenche.
    """
    import ctypes
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class PRINTER_INFO_4(ctypes.Structure):
        _fields_ = [
            ("pPrinterName", wintypes.LPWSTR),
            ("pServerName", wintypes.LPWSTR),
            ("Attributes", wintypes.DWORD),
        ]

    flags = 0x00000002 | 0x00000004  # LOCAL | CONNECTIONS
    needed = wintypes.DWORD(0)
    returned = wintypes.DWORD(0)
    winspool.EnumPrintersW.argtypes = [
        wintypes.DWORD,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    winspool.EnumPrintersW.restype = wintypes.BOOL
    winspool.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(needed), ctypes.byref(returned))
    if not needed.value:
        return []
    buffer = ctypes.create_string_buffer(needed.value)
    if not winspool.EnumPrintersW(flags, None, 4, buffer, needed.value, ctypes.byref(needed), ctypes.byref(returned)):
        return []
    entries = ctypes.cast(buffer, ctypes.POINTER(PRINTER_INFO_4))
    return [entries[i].pPrinterName for i in range(returned.value) if entries[i].pPrinterName]


def _write_private_json(path: Path, payload: dict) -> None:
    """Grava credenciais sem janela 0644 e substitui o arquivo atomicamente."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        path.chmod(0o600)
    except BaseException:
        try:
            temporary.unlink()
        except OSError:
            logger.warning("não foi possível remover o arquivo temporário %s", temporary, exc_info=True)
        raise


def write_config(
    path: Path,
    *,
    queue: str,
    origin: str,
    origins: tuple[str, ...] = (),
    token: str = "",
    server_url: str = "",
    station_ref: str = "",
    agent_id: str = "",
    relay_token: str = "",
    token_source: str = "",
) -> tuple[dict, bool]:
    """Escreve a config, ou preserva a que já existe.

    ``token`` vem do Admin, que é quem tem o par. Sem ele o agente gera um e
    imprime na tela — caminho de emergência, para quem estiver no balcão sem
    acesso ao Admin.

    Reinstalar NÃO troca o token guardado, a não ser que venha um explícito: o
    PDV ficaria batendo com o velho e levando 401 até alguém acertar os dois
    lados — e ninguém quer descobrir isso no meio de um sábado.
    """
    relay_requested = any((server_url, station_ref, agent_id, relay_token))
    requested_origins = []
    for candidate in (origin, *origins):
        normalized = str(candidate or "").strip().rstrip("/")
        if normalized and normalized not in requested_origins:
            requested_origins.append(normalized)
    if path.exists():
        config = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        fonte = token_source or "command"  # `token_source`: pairing, command ou generated (#5702)
        if token and (config.get("token"), config.get("token_source")) != (token, fonte):
            config.update(token=token, token_source=fonte)
            changed = True
        # Reinstalar amplia somente com origens operacionais declaradas pelo
        # Admin e preserva exceções existentes. Assim uma estação já usada no
        # PDV passa a aceitar Produção sem apagar o PDV nem abrir para qualquer
        # site.
        current_origins = list(config.get("allowed_origins") or [])
        merged_origins = list(dict.fromkeys([*current_origins, *requested_origins]))
        if merged_origins != current_origins:
            config["allowed_origins"] = merged_origins
            changed = True
        if relay_requested:
            relay_values = {
                "server_url": server_url,
                "station_ref": station_ref,
                "agent_id": agent_id or str(config.get("agent_id") or uuid.uuid4()),
                "relay_token": relay_token,
            }
            for key, value in relay_values.items():
                if value and value != config.get(key):
                    config[key] = value
                    changed = True
        # Valida antes de substituir. Config insegura (`0.0.0.0`) ou relay
        # parcial não entra em serviço por acidente.
        AgentConfig.from_dict(config)
        if changed:
            _write_private_json(path, config)
        else:
            path.chmod(0o600)
        return config, changed
    import secrets

    config = {
        "queue": queue,
        "token": token or secrets.token_urlsafe(32),
        "token_source": (token_source or "command") if token else "generated",
        "port": 47811,
        "host": "127.0.0.1",
        # Sem origem declarada a lista fica vazia e pedidos COM Origin são
        # recusados. CLI local e relay não enviam Origin e seguem funcionando.
        "allowed_origins": requested_origins,
    }
    if relay_requested:
        config.update(
            {
                "server_url": server_url,
                "station_ref": station_ref,
                "agent_id": agent_id or str(uuid.uuid4()),
                "relay_token": relay_token,
            }
        )
    AgentConfig.from_dict(config)
    _write_private_json(path, config)
    return config, True


def _arg_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1] if flag in argv and len(argv) > argv.index(flag) + 1 else ""


def _arg_values(argv: list[str], flag: str) -> tuple[str, ...]:
    """Todos os valores de uma opção repetível, na ordem informada."""
    return tuple(argv[index + 1] for index, value in enumerate(argv[:-1]) if value == flag)


def stop_legacy_service() -> None:
    """Derruba o serviço do nome antigo, ANTES de subir o novo.

    Só parar não basta: enquanto a unit/tarefa antiga existir, ela ressuscita no
    próximo boot e volta a segurar a porta. Por isso o serviço é parado,
    desabilitado e o arquivo dele apagado.

    Tolerante de propósito — numa máquina nova nada disso existe, e não achar o
    serviço antigo não é erro. Erro é deixá-lo vivo: dois agentes disputando a
    47811 é uma disputa que o velho ganha, porque ele chegou primeiro.
    """
    if IS_WINDOWS:
        _run_quiet(["schtasks", "/end", "/tn", LEGACY_WINDOWS_TASK_NAME])
        _run_quiet(["schtasks", "/delete", "/f", "/tn", LEGACY_WINDOWS_TASK_NAME])
        # A pasta Inicializar é o fallback de quando o agendador recusa. Um
        # `.cmd` esquecido lá sobe o agente antigo a cada logon, e aí a máquina
        # volta a ter o problema no dia seguinte, quando ninguém liga uma coisa
        # à outra.
        _rm(_windows_startup_dir() / LEGACY_WINDOWS_LAUNCHER)
        return
    if IS_MACOS:
        _run_quiet(["launchctl", "bootout", f"gui/{os.getuid()}/{LEGACY_LAUNCH_AGENT_LABEL}"])
        _rm(LEGACY_LAUNCH_AGENT_PATH)
        return
    _run_quiet(["systemctl", "--user", "stop", LEGACY_SERVICE_NAME])
    _run_quiet(["systemctl", "--user", "disable", LEGACY_SERVICE_NAME])
    _rm(LEGACY_UNIT_PATH)
    _run_quiet(["systemctl", "--user", "daemon-reload"])


def _run_quiet(cmd: list[str]) -> None:
    """Roda e engole o resultado.

    Faxina não tem direito de derrubar a instalação: parar um serviço que não
    existe, numa máquina que nunca teve o agente antigo, é o resultado desejado
    — e nem o comando precisa existir.
    """
    try:
        subprocess.run(cmd, capture_output=True, check=False)
    except OSError:  # silêncio-deliberado: faxina aceita serviço/comando legado ausente
        pass


def _rm(path: Path) -> None:
    """Apaga se existir. Arquivo que já não está lá é o resultado desejado."""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        print(f"aviso: não consegui apagar {path} ({exc}).")


def migrate_legacy_config() -> None:
    """Traz o ``agent.json`` do nome antigo, se ele ainda estiver lá.

    Mover, e não copiar: duas configs na mesma máquina é como o token do PDV e o
    do agente acabam diferentes sem ninguém entender. Não mexe se a config nova
    já existe — a atual é a que manda.
    """
    if DEFAULT_CONFIG_PATH.exists():
        return
    for antiga in LEGACY_CONFIG_PATHS:
        if not antiga.exists():
            continue
        DEFAULT_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(antiga), str(DEFAULT_CONFIG_PATH))
        print(f"config movida de {antiga} para {DEFAULT_CONFIG_PATH}")
        return


def _windows_startup_dir() -> Path:
    """Pasta Inicializar do usuário — não precisa de agendador nem privilégio."""
    return (
        Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


def _autostart_linux(target: Path) -> None:
    if not shutil.which("systemctl"):
        print(f"aviso: sem systemctl. Suba na mão: python3 {target}")
        return
    UNIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    UNIT_PATH.write_text(_unit_text(target), encoding="utf-8")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", SERVICE_NAME], check=False)
    # `restart`, não `enable --now`. O `--now` só SOBE o serviço parado: se já
    # estiver rodando, ele não faz nada — e reinstalar por cima trocava o
    # arquivo enquanto o processo velho seguia servindo o código velho. Foi
    # assim que o balcão baixou o agente novo, reinstalou, e continuou
    # respondendo "rota desconhecida" ao /print que só existe na versão nova.
    # Windows e macOS já reiniciavam de fato (`schtasks /run`, `bootout` +
    # `bootstrap`); só o Linux ficava com o processo antigo.
    subprocess.run(["systemctl", "--user", "restart", SERVICE_NAME], check=False)
    # Sem linger o agente só existe enquanto alguém estiver logado na sessão
    # gráfica — e morre no logout, que é exatamente quando ninguém percebe.
    user = os.environ.get("USER", "")
    linger = subprocess.run(["loginctl", "enable-linger", user], capture_output=True, check=False)
    if linger.returncode != 0:
        print(f"aviso: rode 'sudo loginctl enable-linger {user}'.")


def _autostart_macos(target: Path) -> None:
    LAUNCH_AGENT_PATH.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENT_PATH.write_text(_plist_text(target), encoding="utf-8")
    # `bootout` antes de `bootstrap`: recarregar por cima de um agente já
    # registrado é erro, e reinstalar tem que ser idempotente.
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LAUNCH_AGENT_LABEL}"], capture_output=True, check=False)
    loaded = subprocess.run(
        ["launchctl", "bootstrap", domain, str(LAUNCH_AGENT_PATH)], capture_output=True, check=False
    )
    if loaded.returncode != 0:
        # `bootstrap` é do launchd moderno; em macOS antigo só existe `load`.
        subprocess.run(["launchctl", "load", "-w", str(LAUNCH_AGENT_PATH)], capture_output=True, check=False)


def _windows_launcher(target: Path) -> Path:
    """Um `.cmd` que sobe o agente: o que a pasta Inicializar roda, e o dos dois cliques na mão.

    O `cmd` lê o arquivo na página de código da máquina (850 no Brasil). Sem o `chcp`, o perfil
    "João" virava outro caminho e o agente não subia no logon seguinte. O `%` do caminho se dobra
    para não virar variável, e o `start` fecha a janela preta assim que o agente sobe.
    """
    launcher = INSTALL_DIR / WINDOWS_LAUNCHER_NAME
    runner, alvo, opcao, log = (parte.replace("%", "%%") for parte in _windows_agent_command(target))
    linhas = ("@echo off", "chcp 65001 >nul", f'start "" "{runner}" "{alvo}" {opcao} "{log}"')
    launcher.write_bytes("".join(f"{linha}\r\n" for linha in linhas).encode("utf-8"))
    return launcher


def _windows_task_xml(target: Path) -> str:
    """A tarefa do logon de quem instala, com o comando inteiro e sem as regras de fábrica do agendador.

    Pelo `/tr` a tarefa vale para o logon de qualquer pessoa, e o Windows a nega a quem não é
    administrador; com o `UserId` de quem instala, aceita. O `/tr` também troca as letras com acento
    do caminho ("João" vira "Joao") e a tarefa aponta para um arquivo que não existe. E a de fábrica
    não sobe com o computador na bateria e encerra o programa na queda de luz ou depois de 72 horas:
    aqui o programa é o próprio agente, então as três regras saem.
    """
    runner, alvo, opcao, log = _windows_agent_command(target)
    de_quem = "".join(f"<UserId>{html.escape(nome)}</UserId>" for nome in _usuario_do_windows()[:1])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled>{de_quem}</LogonTrigger></Triggers>
  <Principals><Principal id="Author">{de_quem}<LogonType>InteractiveToken</LogonType></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{html.escape(runner)}</Command>
    <Arguments>{html.escape(f'"{alvo}" {opcao} "{log}"')}</Arguments>
  </Exec></Actions>
</Task>
"""


def _texto_do_windows(saida: bytes) -> str:
    """O que um comando do Windows escreveu: UTF-8 ou a página da máquina, conforme o console ("João", e não "JoÃ£o")."""
    for pagina in ("utf-8", "oem"):
        try:
            return (saida or b"").decode(pagina).strip()
        except (UnicodeDecodeError, LookupError):  # silêncio-deliberado: tenta a próxima; fora do Windows não há "oem"
            continue
    return saida.decode("utf-8", "replace").strip()


def _usuario_do_windows() -> list[str]:
    """Como o agendador chama quem está logado: o SID, que não tem acento para errar, e os dois nomes."""
    try:
        lido = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, check=False).stdout
    except OSError:  # silêncio-deliberado: sem whoami vale o nome do ambiente
        lido = b""
    linhas = [linha for linha in csv.reader(_texto_do_windows(lido).splitlines()) if len(linha) == 2]
    nomes = [nome for conta, sid in linhas if sid.startswith("S-1-") for nome in (sid, conta)]
    do_ambiente = "\\".join(filter(None, (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME"))))
    return nomes + ([do_ambiente] if do_ambiente else [])


def _windows_agent_command(target: Path) -> list[str]:
    """O comando que sobe o agente no Windows: o mesmo no launcher e na subida direta.

    `pythonw` para não abrir janela de console no balcão.
    """
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else Path(sys.executable)
    return [str(runner), str(target), "--log-file", str(LOG_PATH)]


def _windows_listener_pids(port: int) -> list[str]:
    """PIDs que ESCUTAM na porta do agente, lidos do `netstat -ano`."""
    try:
        listed = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, check=False)
    except OSError:  # silêncio-deliberado: sem netstat não há quem derrubar pela porta; o /end da tarefa já foi
        return []
    pids = []
    for line in (listed.stdout or b"").decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(f":{port}"):
            if parts[4].isdigit() and parts[4] not in pids:
                pids.append(parts[4])
    return pids


def _stop_running_windows_agent(port: int) -> None:
    """Derruba o agente que está no ar, ANTES de subir o novo.

    `schtasks /run` não abre uma segunda instância de tarefa que já está
    rodando, e `schtasks /create /f` troca a definição sem parar o processo.
    Reinstalar por cima deixava o agente ANTIGO de pé, com o `agent.json` antigo
    na memória: origens e token de antes. Com o mesmo arquivo, o `build` batia, o
    instalador dizia pronto, e o PDV seguia recusado (HELP-0001, 21/12/2026).
    Linux (`restart`) e macOS (`bootout` + `bootstrap`) já faziam isto.

    Só derruba processo Python: outro programa na porta é diagnóstico (o
    instalador reprova e diz quem está lá), nunca alvo.
    """
    _run_quiet(["schtasks", "/end", "/tn", WINDOWS_TASK_NAME])
    for pid in _windows_listener_pids(port):
        try:
            found = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, check=False
            )
        except OSError:  # silêncio-deliberado: sem tasklist não se confirma que é o agente; o instalador mede a porta depois
            continue
        if _is_python_image((found.stdout or b"").decode("utf-8", "replace")):
            _run_quiet(["taskkill", "/PID", pid, "/T", "/F"])


def _is_python_image(tasklist_csv: str) -> bool:
    """A primeira coluna do `tasklist /FO CSV` é o executável do Python, e nada além dele?

    O nome inteiro, não um pedaço: `not-python-agent.exe` na porta é outro
    programa, e derrubá-lo seria o instalador quebrando a máquina de alguém.
    """
    for row in csv.reader(tasklist_csv.splitlines()):
        if row and _PYTHON_IMAGE.fullmatch(row[0].strip()):
            return True
    return False


#: `python.exe`, `pythonw.exe` e os com versão (`python3.12.exe`), em qualquer caixa.
_PYTHON_IMAGE = re.compile(r"pythonw?(\d+(\.\d+)*)?\.exe", re.IGNORECASE)


def _autostart_windows(target: Path, port: int = 47811) -> None:
    """Deixa pronto o início automático e SÓ ENTÃO troca o agente que atende pelo novo.

    Tarefa agendada no logon de quem instala; recusada, o launcher vai para a pasta Inicializar. Nada
    disso precisa do agente antigo no chão, então o que pode falhar (arquivo travado, agendador que
    nega) falha com ele de pé. Derrubado, o `finally` sobe o novo aconteça o que acontecer: a pasta
    Inicializar só age no PRÓXIMO logon, e a gaveta do PDV não espera por ele (DEV-2026-1489).
    """
    recusas = {}
    try:
        tarefa = INSTALL_DIR / "inicio-automatico.xml"
        tarefa.write_text(_windows_task_xml(target), encoding="utf-16")
        created = subprocess.run(
            ["schtasks", "/create", "/f", "/tn", WINDOWS_TASK_NAME, "/xml", str(tarefa)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # a recusa do schtasks sai no erro, e é o motivo que se conta
            check=False,
        )
        if created.returncode != 0:
            recusas["task"] = f"o agendador recusou a tarefa ({(_texto_do_windows(created.stdout) or 'schtasks falhou')[:80]})"
    except OSError as exc:
        recusas["task"] = f"não consegui preparar a tarefa agendada ({exc.__class__.__name__})"

    pela_tarefa = "task" not in recusas or _a_tarefa_me_serve()[0]  # recusada a troca, a de antes ainda pode servir
    launcher, copia = INSTALL_DIR / WINDOWS_LAUNCHER_NAME, _windows_startup_dir() / WINDOWS_LAUNCHER_NAME
    try:
        _windows_launcher(target)
        if not pela_tarefa:
            copia.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(launcher, copia)
    except OSError as exc:
        recusas["startup"] = f"não consegui pôr o atalho na pasta Inicializar ({exc.__class__.__name__})"
    if pela_tarefa:
        # A cópia de uma instalação anterior sem a tarefa subiria um segundo agente a cada logon.
        _rm(copia)
    estado = _conferir_inicio_automatico(recusas)
    if estado["mode"] == "startup":
        print(f"aviso: {estado['reason']}.\n       O agente vai voltar pela pasta Inicializar: {copia}")
    elif estado["mode"] == "none":
        print(f"aviso: {estado['reason']}.")
        print("       Ao reiniciar o computador, o agente NÃO volta sozinho. Feche o que estiver usando a pasta")
        print(f"       {INSTALL_DIR} e abra o instalador de novo.")

    try:
        stop_legacy_service()
        _stop_running_windows_agent(port)
    finally:
        if not pela_tarefa or not _rodar_a_tarefa():
            _start_windows_agent(target, launcher)


def _rodar_a_tarefa() -> bool:
    try:
        rodou = subprocess.run(["schtasks", "/run", "/tn", WINDOWS_TASK_NAME], capture_output=True, check=False)
    except OSError:  # silêncio-deliberado: quem chama sobe o agente direto
        return False
    return rodou.returncode == 0


#: O início automático conferido no boot deste processo; vazio fora do Windows (#5735).
INICIO_AUTOMATICO: dict = {}


def _gravar_inicio_automatico(modo: str, motivos: list, recusas: dict) -> dict:
    """Grava o conferido, com cada recusa guardada à parte até a causa dela sumir; devolve o que se conta."""
    motivo = "; ".join(filter(None, motivos))[:240]
    estado = {"mode": modo, "reason": motivo, "checked_at": _agora_iso_utc()}
    try:
        _write_private_json(INSTALL_DIR / AUTOSTART_STATE_NAME, {**estado, "refused": recusas})
    except OSError as exc:  # o /health e o servidor ainda sabem pelo processo; o log diz que não gravou
        logger.error("início automático: não consegui gravar %s (%s)", INSTALL_DIR / AUTOSTART_STATE_NAME, exc)
    return estado


def _inicializar_desligado() -> bool:
    """Alguém desativou o agente na lista de aplicativos de inicialização? O arquivo continua na pasta."""
    try:
        import winreg

        chave = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave) as aprovados:
            valor, _tipo = winreg.QueryValueEx(aprovados, WINDOWS_LAUNCHER_NAME)
    except (ImportError, OSError):  # silêncio-deliberado: sem registro, ninguém desativou
        return False
    return bool(valor) and valor[0] % 2 == 1  # par é ligado; ímpar, desativado


def _a_tarefa_me_serve() -> tuple[bool, str]:
    """A tarefa sobe o agente no próximo logon DESTE usuário? Se existe e não serve, por quê."""
    try:
        lida = subprocess.run(["schtasks", "/query", "/tn", WINDOWS_TASK_NAME, "/xml"], capture_output=True, check=False)
    except OSError:  # silêncio-deliberado: sem schtasks não há tarefa
        return False, ""
    if lida.returncode != 0:
        return False, ""
    texto = lida.stdout.decode("utf-16", "replace") if b"\0" in lida.stdout else _texto_do_windows(lida.stdout)
    try:
        # A declaração diz UTF-16 até quando o console entrega na página da máquina.
        tarefa = ET.fromstring(texto[max(texto.find("<Task"), 0):])
    except ET.ParseError:
        return False, "não consegui ler a tarefa agendada"

    def ligado(no) -> bool:
        return (no.findtext("{*}Enabled") or "true").strip().lower() != "false"

    def meu(no) -> bool:  # sem dono, é de todos
        dono = (no.findtext("{*}UserId") or "").strip().casefold()
        return not dono or dono in eu

    eu = {nome.casefold() for nome in _usuario_do_windows()}
    gatilhos = [no for no in tarefa.iterfind("{*}Triggers/{*}LogonTrigger") if ligado(no)]
    if not gatilhos or not all(map(ligado, tarefa.iterfind("{*}Settings"))):
        return False, "a tarefa agendada está desativada no Agendador"
    if not any(map(meu, gatilhos)) or not all(map(meu, tarefa.iterfind("{*}Principals/{*}Principal"))):
        return False, "a tarefa agendada é de outro usuário do Windows"
    programa = (tarefa.findtext(".//{*}Command") or "").strip().strip('"')
    if programa and not Path(programa).exists():
        return False, "a tarefa agendada procura um arquivo que não existe"
    return True, ""


def _conferir_inicio_automatico(recusas: dict | None = None) -> dict:
    """ESTE usuário vai ter o agente no próximo logon? Conferido no sistema.

    `recusas` é o que o instalador acabou de ouvir; no boot vale o gravado. Cada recusa fica até a
    causa dela sumir: a do agendador, com uma tarefa que serve; a da pasta, com o atalho lá.
    """
    serve, da_tarefa = _a_tarefa_me_serve()
    if serve:
        return _gravar_inicio_automatico("task", [], {})
    tem_atalho = (_windows_startup_dir() / WINDOWS_LAUNCHER_NAME).is_file()
    if recusas is None:
        recusas = _recusas_gravadas(sem_tarefa=not da_tarefa, sem_atalho=not tem_atalho)
    if tem_atalho:
        recusas.pop("startup", None)
    motivos = [da_tarefa, recusas.get("task")]
    if tem_atalho and not _inicializar_desligado():
        return _gravar_inicio_automatico("startup", motivos, recusas)
    motivos.append("o agente está desativado nos aplicativos de inicialização" if tem_atalho else recusas.get("startup"))
    return _gravar_inicio_automatico(
        "none", motivos if any(motivos) else ["nem a tarefa agendada nem a pasta Inicializar"], recusas
    )


def _recusas_gravadas(*, sem_tarefa: bool, sem_atalho: bool) -> dict:
    """As recusas da última conferência, mais o que estava de pé nela e sumiu."""
    try:
        gravado = json.loads((INSTALL_DIR / AUTOSTART_STATE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # silêncio-deliberado: sem registro (instalado antes do #5735), vale o conferido
        gravado = {}
    gravado = gravado if isinstance(gravado, dict) else {}
    recusas = gravado.get("refused")
    if not isinstance(recusas, dict):  # gravado pelo agente do #5735, que guardava um motivo só
        recusas = {"task": str(gravado["reason"])[:120]} if gravado.get("reason") else {}
    if sem_tarefa and gravado.get("mode") == "task":
        recusas["task"] = "a tarefa agendada sumiu"
    if sem_atalho and gravado.get("mode") == "startup":
        recusas["startup"] = "o atalho da pasta Inicializar sumiu"
    return recusas


def _start_windows_agent(target: Path, launcher: Path) -> None:
    """Sobe o agente agora, solto do instalador e sem janela.

    O mesmo comando do launcher, mas direto no `pythonw`, sem passar pelo
    `cmd.exe`: um perfil com `&` ou `^` no caminho seria lido pelo `cmd` como
    outro comando, e o agente não subiria. Solto (`DETACHED_PROCESS`, grupo
    próprio) para sobreviver ao terminal do instalador fechando. Se nem isto
    der, o instalador já mede a porta logo depois e diz que o agente não subiu.
    """
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
    )
    try:
        subprocess.Popen(
            _windows_agent_command(target),
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        print(f"       Não consegui subir o agente agora ({exc}). Suba na mão: {launcher}")


def _escolher_fila(queues: list[str], rotulo: str) -> str:
    """Escolha por NÚMERO, não digitando o nome do dispositivo.

    Nome de fila do CUPS costuma ser coisa como `EPSON_TM-T20X_Receipt5` — quem
    instala no balcão erra um caractere, o instalador recusa, e a pessoa acha que
    a impressora é que está com problema. Um dígito não tem como sair errado.
    O nome ainda é aceito, para quem já sabe o que quer e para o `--queue`.
    """
    if len(queues) == 1:
        # Uma só: já é a resposta. Perguntar "qual das 1?" é cerimônia.
        unica = queues[0]
        resposta = input(f"Usar a impressora '{unica}'? [S/n] ").strip().lower()
        return "" if resposta.startswith("n") else unica

    print(f"{rotulo.capitalize()}:")
    for i, name in enumerate(queues, start=1):
        print(f"  {i}) {name}")
    escolha = input(f"Número da impressora térmica [1-{len(queues)}]: ").strip()
    if escolha.isdigit() and 1 <= int(escolha) <= len(queues):
        return queues[int(escolha) - 1]
    # Não é número: pode ser o nome digitado, e recusar aqui seria pedantismo.
    return escolha


# ── Diagnóstico e leitura do pino ─────────────────────────────────────────
#
# Quem opera o balcão não tem terminal, não tem `od`, não tem paciência para
# `printf '\x10\x04\x03' | sudo tee`. Cada comando digitado à mão é uma chance
# de errar e concluir que o defeito é da impressora. Estes dois comandos existem
# para que a resposta caiba numa linha e o diagnóstico seja do programa, não da
# pessoa.


def _mascarar(token: str, keep: int = 4) -> str:
    """As pontas do token: ``FxYA…8eRA``. Igual ao `mask_badge` do servidor.

    O agente não importa código do Django (é stdlib pura, roda sozinho no
    balcão), então a regra está escrita duas vezes de propósito. O que não pode
    divergir é o FORMATO: máscaras diferentes nos dois lados não dariam para
    comparar, que é exatamente para o que elas servem aqui.
    """
    token = (token or "").strip()
    if len(token) <= keep * 2:
        return token or "(vazio)"
    return f"{token[:keep]}…{token[-keep:]}"


def doctor() -> int:
    """`--doctor`: responde, de uma vez, se este balcão está são."""
    print("\nAgente do balcão — diagnóstico\n")
    tudo_certo = True

    esperado = build_id()
    print(f"  versão deste arquivo ..... {esperado}")

    # ⚠️ O diagnóstico NÃO pode morrer no primeiro problema que encontra: sem
    # config ele saía com SystemExit e nem chegava a olhar o serviço ou a
    # impressora. Ferramenta de diagnóstico que aborta no primeiro achado obriga
    # a pessoa a consertar às cegas, um item por vez.
    try:
        config = AgentConfig.load(DEFAULT_CONFIG_PATH)
    except SystemExit as exc:
        print(f"  config .................. ✗ {str(exc).splitlines()[0]}")
        print("\n  Sem config o agente não sobe. Reinstale pelo gestor.\n")
        return 1
    print(f"  config ................... {DEFAULT_CONFIG_PATH}")
    # ⚠️ O TOKEN é a única falha que produz "token inválido" no PDV, e era a única
    # coisa que este diagnóstico não olhava: dizia "tudo certo" enquanto o par
    # estava desencontrado. Mostrar as pontas dá onde comparar com o Admin sem
    # revelar a credencial — a mesma máscara que a folha do crachá e a tela do
    # terminal usam (`mask_badge`), para os três serem comparáveis entre si.
    print(f"  token no arquivo ......... {_mascarar(config.token)}")
    if config.relay_enabled:
        print(f"  relay .................... ativo → {config.server_url}")
        print(f"  estação/agente ........... {config.station_ref} / {config.agent_id}")
        print("  credencial do relay ...... configurada (não exibida)")
        if JOURNAL_PATH.exists():
            journal = RelayJournal(JOURNAL_PATH)
            resumo = ", ".join(f"{state}={amount}" for state, amount in sorted(journal.counts().items())) or "vazio"
            print(f"  journal do relay ......... {resumo}")
            print(f"  ACKs pendentes ............ {len(journal.pending_acknowledgements())}")
        else:
            print("  journal do relay ......... ainda sem trabalhos")
    else:
        print("  relay .................... desativado (modo local)")
    for printer in config.extra_printers:
        fila_extra = probe_queue(printer.queue)
        ok_extra = bool(fila_extra.get("ok"))
        print(
            f"  impressora extra ......... {printer.ref} → {printer.queue}: "
            + ("aceitando ✓" if ok_extra else f"{fila_extra.get('reason') or 'não aceita trabalho'} ✗")
        )
        print(f"     estação/agente ........ {printer.station_ref} / {printer.agent_id} (credencial não exibida)")
        caminho = journal_path_for(printer.ref)
        if caminho.exists():
            diario = RelayJournal(caminho)
            resumo = ", ".join(f"{state}={amount}" for state, amount in sorted(diario.counts().items())) or "vazio"
            print(f"     journal ............... {resumo}")
        else:
            print("     journal ............... ainda sem trabalhos")
        tudo_certo = tudo_certo and ok_extra
    for invalida in config.invalid_extra_printers:
        nome = invalida.get("ref") or f"item {invalida.get('index')}"
        print(f"  impressora extra ......... {nome}: IGNORADA ✗")
        print(f"     ✗ {invalida['detail']}")
        print("       a impressora do balcão não é afetada; corrija o item e reinicie.")
        tudo_certo = False

    saude = _wait_until_listening({"port": config.port}, seconds=3)
    if saude is None:
        print("  versão no ar ............. ninguém respondeu na porta")
        print(f"     ✗ o agente não está rodando. Reinstale, ou suba com: python3 {Path(__file__).resolve()}")
        tudo_certo = False
    else:
        rodando = str(saude.get("build") or "?")
        igual = rodando == esperado
        print(f"  versão no ar ............. {rodando}" + ("   ✓" if igual else "   ✗ DIFERENTE"))
        if not igual:
            print("     ✗ quem responde não é este arquivo: a última instalação não pegou.")
            print(f"       na porta: {_quem_ocupa_a_porta(config.port)}")
            print(f"       derrube:  {_comando_de_parada()}")
            tudo_certo = False

        # ⚠️ O TOKEN DO PROCESSO VIVO, que é quem o navegador interroga.
        #
        # Reinstalar troca o `agent.json` sem tocar no `.py`: o `build` fica
        # idêntico, o arquivo tem o token novo, e o processo que está no ar segue
        # com o antigo carregado na memória desde que subiu. O diagnóstico dizia
        # "tudo certo" comparando o arquivo, enquanto o PDV levava 401 do
        # processo. Reiniciar o serviço é o conserto, e sem esta linha não havia
        # como chegar a essa conclusão.
        vivo = str(saude.get("token_hint") or "")
        if not vivo:
            print("  token no ar .............. o agente no ar é anterior a este diagnóstico")
            print("     reinstale pelo gestor para o `--doctor` poder comparar os dois.")
        else:
            bate = vivo == _mascarar(config.token)
            print(f"  token no ar .............. {vivo}" + ("   ✓" if bate else "   ✗ DIFERENTE DO ARQUIVO"))
            if not bate:
                print("     ✗ o processo no ar subiu com outro token: por isso o PDV diz")
                print("       'token inválido' enquanto a linha de comando funciona (ela lê")
                print("       o arquivo; o navegador fala com o processo).")
                print(f"       reinicie:  {_comando_de_parada()}")
                print("       e suba de novo pelo comando do gestor.")
                tudo_certo = False

    if IS_WINDOWS and len(_windows_listener_pids(config.port)) > 1:
        # Agente anterior ao #5621 liga com SO_REUSEADDR: dois escutam e cada pedido cai num deles.
        print(f"  na porta ................. ✗ mais de um: {_quem_ocupa_a_porta(config.port)}")
        print("     ✗ cada pedido do PDV cai num deles sem regra. Deixe um só:")
        print(f"       derrube: {_comando_de_parada()}, e reinstale pelo gestor.")
        tudo_certo = False

    if sys.platform.startswith("linux"):
        atual = _servico_ativo(SERVICE_NAME)
        antigo = _servico_ativo(LEGACY_SERVICE_NAME)
        print(f"  serviço .................. {SERVICE_NAME}: {'ativo ✓' if atual else 'PARADO ✗'}")
        print(f"  serviço antigo ........... {'AINDA EXISTE ✗' if antigo else 'removido ✓'}")
        if antigo:
            print("     ✗ o antigo segura a porta e impede o novo de subir.")
            print(f"       derrube: systemctl --user stop {LEGACY_SERVICE_NAME}")
        tudo_certo = tudo_certo and atual and not antigo

    fila = probe_queue(config.queue)
    ok_fila = bool(fila.get("ok"))
    print(
        f"  impressora ............... {config.queue}: "
        + ("aceitando ✓" if ok_fila else f"{fila.get('reason') or 'não aceita trabalho'} ✗")
    )
    tudo_certo = tudo_certo and ok_fila

    # ⚠️ A trava da gaveta é o único recurso deste agente que fica DESLIGADO em
    # silêncio: sem medição, `/drawer` responde "não sei", o PDV nunca trava, e
    # nada em lugar nenhum diz que a proteção não existe. Um balcão sem medição
    # parecia idêntico a um balcão protegido.
    medido = config.trava_armada
    print(
        "  trava da gaveta .......... " + ("ARMADA ✓ (polaridade medida nesta estação)" if medido else "sem medição ✗")
    )
    if not medido:
        print("     ✗ o PDV não consegue saber se a gaveta ficou aberta, e a trava")
        print("       da próxima venda nunca vai agir neste balcão.")
        print(f"       meça: {sys.executable} {Path(__file__).resolve()} --drawer-status")
        tudo_certo = False

    print("\n  " + ("tudo certo." if tudo_certo else "há o que resolver acima.") + "\n")
    return 0 if tudo_certo else 1


def _servico_ativo(nome: str) -> bool:
    """`is-active` responde 0 só quando o serviço está de pé."""
    if not shutil.which("systemctl"):
        return False
    r = subprocess.run(["systemctl", "--user", "is-active", "--quiet", nome], capture_output=True, check=False)
    return r.returncode == 0


#: `DLE EOT 3` — status em tempo real do conector da gaveta.
#: `DLE EOT n` - status em tempo real. O `n` escolhe QUAL status.
#:
#: ⚠️ Perguntamos os quatro, e nao so o que eu acho ser o certo. A primeira
#: versao usou `n=3` (status de ERRO) e o balcao devolveu 0x12 com a gaveta
#: fechada E aberta - o byte estava certo, a pergunta e que era outra. Pelo
#: manual o pino da gaveta vive no `n=1` (status da impressora, bit 2), mas
#: perguntar os quatro custa milissegundos e dispensa eu estar certo: quem
#: responde qual muda e a impressora, nao a minha memoria.
_DRAWER_STATUS_QUERIES = {
    1: "status da impressora",
    2: "status offline",
    3: "status de erro",
    4: "sensor de papel",
}


def _status_query(n: int) -> bytes:
    return bytes([0x10, 0x04, n])


#: O pino da gaveta (`DLE EOT 1`, bit 2 na TM-T20): o resto do byte muda com papel e tampa.
_PERGUNTA_DA_GAVETA, _BIT_DA_GAVETA = 1, 0x04
#: O salto da gaveta depois do pulso, antes da segunda leitura (o mesmo da tela).
_ESPERA_DO_PULSO = 0.8
#: Depois do salto, o tempo que o sensor tem para ler a gaveta aberta (a prova da trava).
_JANELA_DA_PROVA = 2.5
#: Armada, lê a cada intervalo enquanto alguém olhou na vigia; a pergunta que passa do prazo
#: é abandonada; cada caminho do Windows (spooler, USB) espera o seu.
_INTERVALO_DO_SENSOR, _VIGIA_DO_SENSOR, _PRAZO_DA_LEITURA, _PRAZO_DO_CAMINHO = 0.3, 300.0, 2.5, 1.0
#: Leitura mais velha não diz o estado; sem ela, o `/drawer` espera uma nova (a tela desiste em 1 s).
_IDADE_MAXIMA_DA_LEITURA, _ESPERA_DE_LEITURA_NOVA = 2.5, 0.6
#: Quem acha o canal de status ocupado espera no máximo isto.
_ESPERA_DO_CANAL, _CANAL_OCUPADO = 2.0, "outra pergunta a impressora ainda nao voltou"
_MEDIDA_ANTIGA = "A medição gravada não é só do pino da gaveta. Meça a gaveta de novo."
_TRAVA_DESMENTIDA = "A gaveta abriu pelo sistema e o sensor não viu. Meça a gaveta de novo: a próxima abertura que ele vir libera a trava."
#: Leituras seguidas sem resposta até a estação dizer "não informa" e parar de perguntar.
_LEITURAS_ATE_DESISTIR = 2
#: Uma medição sozinha por vez: duas aberturas quase juntas não se atropelam.
_MEDINDO_SOZINHO = threading.Lock()
#: Quanto a leitura antes do pulso pode atrasar a gaveta. O PDV espera o `/kick`
#: por 3 s, e no Windows uma leitura sem resposta leva até 4 s (spooler e USB).
_PRAZO_ANTES_DO_PULSO = 0.8
_CRIANDO_O_SENSOR = threading.Lock()
_SENSORES: list[SensorDaGaveta] = []  # um por agente; os testes param os seus


def _idade(leitura: Leitura | None) -> float:
    return float("inf") if leitura is None else time.monotonic() - leitura.inicio


_GRAVANDO_A_GAVETA = threading.Lock()


def _vale(cfg: dict, fato: str) -> bool:
    """O fato (`contradicted_at`, `unproven_at`) ainda vale: nenhuma prova boa veio depois dele."""
    return bool(cfg.get(fato)) and cfg[fato] > (cfg.get("proved_at") or "")
_GRAVANDO_A_GAVETA = threading.Lock()


def _gravar_a_gaveta(estado: dict, atual: dict | None) -> tuple[dict, bool]:
    """A única gravação do estado da gaveta no `agent.json`: `(o que vale agora, gravou?)`.

    Tela, terminal, medição sozinha e prova de cada pulso passam por aqui, e cada um traz só o
    que mudou: a medição (`query`, `mask`, `closed_value`) ou o fato da prova. O resto (contagens,
    horas, medição) vem do que já estava gravado, ou de `atual` se o arquivo não abre. Nenhuma
    hora se apaga: a prova boa só grava `proved_at` depois dela. O fato não some no rearme.
    """
    with _GRAVANDO_A_GAVETA:
        try:
            raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        gravado = raw.get("drawer_status") if isinstance(raw, dict) else None
        novo = {**(gravado if isinstance(gravado, dict) else atual or {}), **estado}
        if not isinstance(raw, dict):
            return novo, False
        try:
            DEFAULT_CONFIG_PATH.write_text(json.dumps({**raw, "drawer_status": novo}, indent=2), encoding="utf-8")
        except OSError:
            return novo, False
        return novo, True


def _agora_iso() -> str:
    """UTC com milissegundos: a prova e o fato do mesmo segundo ainda se ordenam."""
    agora = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(agora)) + f".{int(agora % 1 * 1000):03d}Z"


@dataclass(frozen=True)
class Leitura:
    """Uma pergunta ao pino da gaveta: o byte (`None` = sem status válido), o motivo e quando saiu."""

    byte: int | None
    motivo: str
    inicio: float


class SensorDaGaveta:
    """Quem pergunta ao pino da gaveta: uma thread, uma pergunta por vez, nunca presa.

    O `/drawer` esperava a impressora (2 a 4 s no Windows) e a tela desiste em 1 s (L183).
    Armada, lê enquanto alguém olha; fora disso, só quando pedem. A pergunta que passa
    do prazo é abandonada, e outra só sai quando ela voltar.
    """

    def __init__(self, config) -> None:
        self._config = config
        self._cond = threading.Condition()
        self.boa: Leitura | None = None
        self.ultima: Leitura | None = None
        self._pedidos = 0
        self._olhada_ate = 0.0
        self._em_voo: threading.Thread | None = None
        self._parado = False
        _SENSORES.append(self)
        threading.Thread(target=self._rodar, name="sensor-da-gaveta", daemon=True).start()

    def parar(self) -> None:
        with self._cond:
            self._parado = True
            self._cond.notify_all()

    def olhar(self) -> tuple[Leitura | None, Leitura | None]:
        """A última leitura boa e a última tentativa. Quem olha mantém a leitura acesa."""
        with self._cond:
            self._olhada_ate = max(self._olhada_ate, time.monotonic() + _VIGIA_DO_SENSOR)
            return self.boa, self.ultima

    def novas(self, desde: float, ate: float, parar_em=lambda leitura: True) -> list[Leitura]:
        """As leituras que saem a partir de `desde`, até `ate` ou até `parar_em` aceitar uma."""
        if (espera := desde - time.monotonic()) > 0:
            time.sleep(espera)
        lidas: list[Leitura] = []
        with self._cond:
            self._pedidos += 1
            self._olhada_ate = max(self._olhada_ate, ate)
            self._cond.notify_all()
            while (restante := ate - time.monotonic()) > 0:
                if not self._cond.wait_for(lambda d=desde: self.ultima is not None and self.ultima.inicio >= d, restante):
                    break
                lidas.append(self.ultima)
                desde = self.ultima.inicio + 1e-6
                if parar_em(self.ultima):
                    break
        return lidas

    def _rodar(self) -> None:
        while not self._parado:
            with self._cond:
                self._cond.wait_for(lambda: self._pedidos > 0 or self._parado, _INTERVALO_DO_SENSOR)
                olhada = time.monotonic() < self._olhada_ate and self._config().trava_armada
                if not (self._pedidos or olhada):
                    continue
                self._pedidos = 0
            leitura = self._ler()
            with self._cond:
                self.ultima = leitura
                if leitura.byte is not None:
                    self.boa = leitura
                self._cond.notify_all()

    def _ler(self) -> Leitura:
        inicio = time.monotonic()
        if self._em_voo is not None and self._em_voo.is_alive():
            return Leitura(None, "a pergunta anterior ao sensor da gaveta ainda nao voltou", inicio)
        resposta: list[tuple[int | None, str]] = []
        config, query = self._config(), _status_query(_PERGUNTA_DA_GAVETA)
        self._em_voo = threading.Thread(
            target=lambda: resposta.append(_ler_estado(config, query=query)), name="pergunta-a-gaveta", daemon=True
        )
        self._em_voo.start()
        self._em_voo.join(_PRAZO_DA_LEITURA)
        if not resposta:
            return Leitura(None, f"o sensor da gaveta nao respondeu em {_PRAZO_DA_LEITURA:g} s", inicio)
        byte, motivo = resposta[0]  # `_ler_estado` só devolve byte de status (`_status_lido`)
        return Leitura(byte, "" if byte is not None else motivo or "sem resposta do sensor da gaveta", inicio)


#: Compatibilidade interna: os leitores de UMA pergunta ainda usam este.
_DRAWER_STATUS_QUERY = _status_query(1)


def _dispositivos_possiveis() -> list[Path]:
    """Onde o kernel costuma expor a impressora USB, do mais provável ao menos."""
    achados: list[Path] = []
    for padrao in ("/dev/usb/lp*", "/dev/lp*", "/dev/ttyUSB*"):
        achados.extend(sorted(Path("/").glob(padrao.lstrip("/"))))
    return achados


def _status_lido(byte: int) -> tuple[int | None, str]:
    """O byte que a impressora devolveu, só se for status: os leitores mais baixos passam tudo por aqui."""
    if _status_valido(byte):
        return byte, ""
    return None, f"a resposta 0x{byte:02x} nao e status da impressora"


def _ler_pino(device: Path, *, query: bytes = _DRAWER_STATUS_QUERY, timeout: float = 2.0) -> tuple[int | None, str]:
    """Pergunta o estado e lê UM byte. Devolve (byte, motivo-da-falha)."""
    import select

    try:
        fd = os.open(str(device), os.O_RDWR | os.O_NONBLOCK)
    except PermissionError:
        return None, f"sem permissão para abrir {device} (o usuário precisa estar no grupo 'lp')"
    except OSError as exc:
        return None, f"não consegui abrir {device}: {exc}"
    try:
        os.write(fd, query)
        pronto, _, _ = select.select([fd], [], [], timeout)
        if not pronto:
            return None, "a impressora não respondeu (o canal pode ser só de escrita)"
        dados = os.read(fd, 1)
        return _status_lido(dados[0]) if dados else (None, "resposta vazia")
    except OSError as exc:
        return None, f"falha ao conversar com {device}: {exc}"
    finally:
        os.close(fd)


#: Uma pergunta de status por vez: o /print (papel) e o /kick (gaveta) perguntam
#: ao mesmo tempo na venda em dinheiro, e a resposta de um não pode cair no outro.
_CANAL_DE_STATUS = threading.Lock()


def _ler_estado(config, *, query: bytes) -> tuple[int | None, str]:
    """Le um status pelo caminho que ESTE sistema tem, uma pergunta por vez.

    A pergunta abandonada (um `ReadPrinter` preso) nao segura quem vem depois.
    """
    if not _CANAL_DE_STATUS.acquire(timeout=_ESPERA_DO_CANAL):
        return None, _CANAL_OCUPADO
    try:
        return _ler_estado_sem_fila(config, query=query)
    finally:
        _CANAL_DE_STATUS.release()


#: O caminho do Windows que respondeu por ultimo: a proxima pergunta comeca por ele.
_caminho_do_windows = "spooler"


def _ler_estado_sem_fila(config, *, query: bytes) -> tuple[int | None, str]:
    if IS_WINDOWS:
        return _ler_pelo_windows(config.queue, query)
    dispositivos = _dispositivos_possiveis()
    if not dispositivos:
        return None, "dispositivo da impressora nao encontrado"
    return _ler_pino(dispositivos[0], query=query)


def _varre_status(ler) -> dict[int, int]:
    """Pergunta os quatro status e devolve {n: byte} do que respondeu.

    `ler` e uma funcao que recebe a pergunta e devolve (byte, motivo) - assim o
    mesmo varredor serve para o Linux, para o spooler e para o USB direto.
    """
    lidos: dict[int, int] = {}
    for n in sorted(_DRAWER_STATUS_QUERIES):
        byte, _motivo = ler(_status_query(n))
        if byte is not None:
            lidos[n] = byte
    return lidos


def _veredito_da_varredura(fechada: dict[int, int], aberta: dict[int, int]) -> int:
    """Qual dos status muda com a gaveta - e o bit exato dentro dele."""
    print("")
    mudaram = []
    for n, rotulo in sorted(_DRAWER_STATUS_QUERIES.items()):
        f, a = fechada.get(n), aberta.get(n)
        if f is None or a is None:
            print(f"  DLE EOT {n} ({rotulo}): sem resposta")
            continue
        marca = "  <-- MUDOU" if f != a else ""
        print(f"  DLE EOT {n} ({rotulo}): fechada 0x{f:02x} · aberta 0x{a:02x}{marca}")
        if f != a:
            mudaram.append((n, f, a))

    if not mudaram:
        print("\n  Nenhum dos quatro status muda com a gaveta.")
        print("  A impressora responde, mas nao reporta o pino nesta montagem.")
        print("  O que resta e o driver da Epson (OPOS/APD); se nem ele, o")
        print("  controle de gaveta aberta tem que ser fisico (gaveta com alarme).\n")
        return 1

    medida = _medida_da_varredura(fechada, aberta)
    if medida is None:
        print(f"\n  O pino da gaveta (DLE EOT {_PERGUNTA_DA_GAVETA}, bit 0x{_BIT_DA_GAVETA:02x}) nao mudou sozinho.")
        print("  O que mudou foi outra coisa da impressora: medir de novo com ela parada.\n")
        return 1
    print(f"\n  OK, FUNCIONA. `DLE EOT {medida['query']}`, bit 0x{medida['mask']:02x}.")
    if _gravar_a_gaveta(medida, None)[1]:
        print(f"  Aprendido e gravado em {DEFAULT_CONFIG_PATH}.")
        print("  O PDV ja pode avisar quando a gaveta ficar aberta.\n")
    else:
        print("  (nao consegui gravar na config; me mande estas linhas)\n")
    return 0


def _medida_da_varredura(fechada: dict[int, int], aberta: dict[int, int]) -> dict | None:
    """O pino da gaveta (`DLE EOT 1`, bit 0x04) como a config guarda; `None` se só ele não mudou.

    Grava o que ESTA gaveta respondeu. A polaridade varia por montagem: aqui
    medimos fechada=0x16 (bit ligado) e aberta=0x12 (desligado), o inverso do
    que a leitura ingenua do manual sugere. Salvar o medido, e nunca uma
    constante, e o que impede o alerta de nascer invertido.
    """
    f, a = fechada.get(_PERGUNTA_DA_GAVETA), aberta.get(_PERGUNTA_DA_GAVETA)
    # Só o pino, e só ele mudando: o XOR do byte inteiro gravava outro bit como gaveta (L183).
    if not (_status_valido(f) and _status_valido(a)) or f ^ a != _BIT_DA_GAVETA:
        return None
    return {"query": _PERGUNTA_DA_GAVETA, "mask": _BIT_DA_GAVETA, "closed_value": f & _BIT_DA_GAVETA}


def _veredito_do_pino(fechada: int, aberta: int) -> int:
    """A conclusão do experimento. Uma só, para Linux e Windows não divergirem."""
    if fechada == aberta:
        print(f"\n  Os dois bytes sao iguais (0x{fechada:02x}).")
        print("  A impressora responde, mas nao distingue a gaveta - por este")
        print("  caminho nao da. Controle de gaveta aberta tem que ser fisico.\n")
        return 1
    mudou = fechada ^ aberta
    print(f"\n  OK, FUNCIONA. Fechada 0x{fechada:02x}, aberta 0x{aberta:02x} (bit 0x{mudou:02x}).")
    print("  Da para o sistema saber quando a gaveta fica aberta. Me mande estes")
    print("  dois numeros que eu ligo o alerta.\n")
    return 0


#: GUID da interface que o `usbprint.sys` do Windows expoe para impressora USB.
#: Abrir por aqui fala com o DISPOSITIVO, sem passar pelo spooler - que e onde a
#: bidirecionalidade se perde. Documentado pela Microsoft, sem driver de
#: terceiro: e o mesmo caminho que os utilitarios de fabricante usam.
_GUID_USBPRINT = "{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"


def _caminho_usb_windows() -> tuple[str, str]:
    """Descobre o caminho do dispositivo da impressora USB. ("", motivo) se nao achar."""
    import ctypes
    from ctypes import wintypes

    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("InterfaceClassGuid", GUID),
            ("Flags", wintypes.DWORD),
            ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
        ]

    # ⚠️ TODA funcao usada aqui precisa de `argtypes`. Sem isso o ctypes assume
    # `int` de 32 bits para cada argumento, e o handle que o Windows devolve em
    # 64 bits NAO CABE: a chamada morre com "int too long to convert" - erro que
    # parece problema do GUID e nao e. Foi assim que a primeira versao quebrou no
    # balcao, e quebrou duas vezes: na chamada e de novo no `finally`.
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(GUID)]
    ole32.CLSIDFromString.restype = ctypes.c_long

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(GUID),
        wintypes.DWORD,
        ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ]
    setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

    guid = GUID()
    if ole32.CLSIDFromString(_GUID_USBPRINT, ctypes.byref(guid)) != 0:
        return "", "nao consegui montar o identificador da interface USB"

    DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x02, 0x10
    conjunto = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    # `restype=HANDLE` devolve None quando o retorno e NULL; sem tratar, o
    # `finally` receberia None e mascararia o erro real.
    if not conjunto or conjunto == wintypes.HANDLE(-1).value:
        return "", "nao consegui listar as impressoras USB do sistema"

    try:
        interface = SP_DEVICE_INTERFACE_DATA()
        interface.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
        if not setupapi.SetupDiEnumDeviceInterfaces(conjunto, None, ctypes.byref(guid), 0, ctypes.byref(interface)):
            return "", "nenhuma impressora USB encontrada (ela esta ligada e no USB?)"

        # Primeira chamada so para saber o tamanho; a segunda traz o caminho.
        tamanho = wintypes.DWORD(0)
        setupapi.SetupDiGetDeviceInterfaceDetailW(
            conjunto, ctypes.byref(interface), None, 0, ctypes.byref(tamanho), None
        )

        class DETALHE(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("DevicePath", ctypes.c_wchar * (tamanho.value or 256))]

        detalhe = DETALHE()
        # 8 em 64 bits, 6 em 32: o cbSize aqui e do CABECALHO, nao da struct
        # inteira. Passar sizeof(DETALHE) faz a chamada falhar com "parametro
        # invalido", que e o erro mais enganoso desta API.
        detalhe.cbSize = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        if not setupapi.SetupDiGetDeviceInterfaceDetailW(
            conjunto, ctypes.byref(interface), ctypes.byref(detalhe), tamanho, None, None
        ):
            return "", f"nao consegui o caminho do dispositivo (erro {ctypes.get_last_error()})"
        return detalhe.DevicePath, ""
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(conjunto)


def _ler_pino_usb_windows(*, query: bytes = _DRAWER_STATUS_QUERY, timeout: float = 2.0) -> tuple[int | None, str]:
    """Fala com o DISPOSITIVO, sem spooler. E o caminho de quem precisa de resposta."""
    import ctypes
    import time
    from ctypes import wintypes

    caminho, motivo = _caminho_usb_windows()
    if not caminho:
        return None, motivo

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Mesma regra do bloco acima: sem `argtypes` o handle de 64 bits nao passa.
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    GENERIC_READ, GENERIC_WRITE, OPEN_EXISTING = 0x80000000, 0x40000000, 3
    h = kernel32.CreateFileW(caminho, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
    if not h or h == wintypes.HANDLE(-1).value:
        erro = ctypes.get_last_error()
        if erro == 32:  # ERROR_SHARING_VIOLATION
            return None, "o dispositivo esta ocupado - feche o que estiver imprimindo e tente de novo"
        return None, f"nao consegui abrir o dispositivo USB (erro {erro})"
    try:
        escritos = wintypes.DWORD(0)
        buf = ctypes.create_string_buffer(query, len(query))
        if not kernel32.WriteFile(h, buf, len(query), ctypes.byref(escritos), None):
            return None, f"nao consegui perguntar ao dispositivo (erro {ctypes.get_last_error()})"

        lido = wintypes.DWORD(0)
        resposta = ctypes.create_string_buffer(8)
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            if kernel32.ReadFile(h, resposta, 1, ctypes.byref(lido), None) and lido.value:
                return _status_lido(resposta.raw[0])
            time.sleep(0.1)
        return None, "o dispositivo nao devolveu nada nem falando direto com ele"
    finally:
        kernel32.CloseHandle(h)


def _ler_pelo_windows(queue: str, query: bytes) -> tuple[int | None, str]:
    """Spooler ou USB, comecando pelo que respondeu por ultimo (o spooler mudo custava 2 s)."""
    global _caminho_do_windows
    caminhos = {
        "spooler": lambda: _ler_pino_windows(queue, query=query, timeout=_PRAZO_DO_CAMINHO),
        "usb": lambda: _ler_pino_usb_windows(query=query, timeout=_PRAZO_DO_CAMINHO),
    }
    motivo = ""
    for nome in sorted(caminhos, key=lambda nome: nome != _caminho_do_windows):
        byte, motivo = caminhos[nome]()
        if byte is not None:
            _caminho_do_windows = nome
            return byte, ""
    return None, motivo


def _ler_pino_windows(
    queue: str, *, query: bytes = _DRAWER_STATUS_QUERY, timeout: float = 2.0
) -> tuple[int | None, str]:
    """Pergunta o estado pelo spooler e tenta LER a resposta de volta.

    O agente ja conversa com o ``winspool.drv`` para imprimir (``OpenPrinter`` +
    ``WritePrinter``); a mesma biblioteca tem ``ReadPrinter``. Tentar ler nao e
    caminho novo - e uma funcao a mais no canal que ja existe.

    O que NAO e garantido: ler de volta pelo spooler depende de a porta e o
    driver serem bidirecionais, e isso varia por instalacao. Quando nao for,
    ``ReadPrinter`` devolve zero bytes - e a resposta honesta e essa, nao um
    chute. O caminho garantido no Windows e o driver da Epson (OPOS/APD), que
    expoe o estado da gaveta como funcao pronta, mas custa uma instalacao.
    """
    import ctypes
    import time
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class DOC_INFO_1(ctypes.Structure):
        _fields_ = [
            ("pDocName", wintypes.LPWSTR),
            ("pOutputFile", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
        ]

    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    # As de HANDLE puro funcionam hoje por acaso: recebem um objeto ctypes, nao
    # um int cru. Declaradas mesmo assim - a hora em que alguem passar um int
    # (foi o que quebrou a leitura da gaveta) e a hora em que ninguem lembra
    # desta distincao.
    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.StartPagePrinter.restype = wintypes.BOOL
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndPagePrinter.restype = wintypes.BOOL
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL
    winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(DOC_INFO_1)]
    winspool.WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    winspool.ReadPrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]

    handle = wintypes.HANDLE()
    if not winspool.OpenPrinterW(queue, ctypes.byref(handle), None):
        return None, f"nao consegui abrir a impressora '{queue}' (erro {ctypes.get_last_error()})"
    try:
        info = DOC_INFO_1("estado-gaveta", None, "RAW")
        if not winspool.StartDocPrinterW(handle, 1, ctypes.byref(info)):
            return None, f"nao consegui iniciar o trabalho (erro {ctypes.get_last_error()})"
        try:
            winspool.StartPagePrinter(handle)
            escritos = wintypes.DWORD(0)
            buffer = ctypes.create_string_buffer(query, len(query))
            if not winspool.WritePrinter(handle, buffer, len(query), ctypes.byref(escritos)):
                return None, f"nao consegui perguntar a impressora (erro {ctypes.get_last_error()})"
            winspool.EndPagePrinter(handle)
        finally:
            winspool.EndDocPrinter(handle)

        # A resposta nao vem instantanea: a impressora processa e devolve. Sem
        # esta espera a leitura sai vazia e pareceria "nao e bidirecional"
        # quando e so pressa.
        lido = wintypes.DWORD(0)
        resposta = ctypes.create_string_buffer(8)
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            if winspool.ReadPrinter(handle, resposta, 1, ctypes.byref(lido)) and lido.value:
                return _status_lido(resposta.raw[0])
            time.sleep(0.1)
        return None, (
            "a impressora nao devolveu nada. Esta porta provavelmente nao e "
            "bidirecional pelo spooler - o caminho garantido no Windows e o "
            "driver da Epson (OPOS/APD)"
        )
    finally:
        winspool.ClosePrinter(handle)


def _drawer_status_windows() -> int:
    """O mesmo experimento do Linux, pelo canal que o Windows tem."""
    config = AgentConfig.load(DEFAULT_CONFIG_PATH)
    print(f"\nLendo pela impressora '{config.queue}' (spooler do Windows ou USB direto)")

    # O mesmo leitor do /drawer: spooler ou USB, so byte de status, cada caminho no seu prazo.
    def ler(q):
        return _ler_pelo_windows(config.queue, q)

    byte, motivo = ler(_status_query(1))
    if byte is None:
        print(f"  x {motivo}")
        print("\n  Nao da para ler o estado da gaveta nesta maquina.")
        print("  Isso NAO e defeito da impressora: o comando existe e ela responde.")
        print("  O caminho que resta e o driver da Epson (OPOS/APD), que expoe o")
        print("  estado como funcao pronta - mas custa uma instalacao aqui.\n")
        return 1

    varreduras: list[dict[int, int]] = []
    for rotulo in ("FECHADA", "ABERTA"):
        input(f"\n  Deixe a gaveta {rotulo} e tecle Enter... ")
        lidos = _varre_status(ler)
        if not lidos:
            print("  x a impressora parou de responder no meio do teste")
            return 1
        varreduras.append(lidos)
        print("  respondeu: " + " · ".join(f"EOT{n}=0x{b:02x}" for n, b in sorted(lidos.items())))

    return _veredito_da_varredura(varreduras[0], varreduras[1])


def drawer_status(argv: list[str]) -> int:
    """`--drawer-status`: descobre se dá para LER se a gaveta está aberta.

    Não afirma nada de antemão. Lê o byte com a gaveta fechada e de novo com ela
    aberta, e compara — se mudar, o estado é legível e o sistema pode passar a
    avisar "gaveta aberta há 3 minutos". Se não mudar, a resposta honesta é que
    por este caminho não dá, e paramos de gastar tempo.
    """
    if IS_WINDOWS:
        return _drawer_status_windows()

    dispositivos = _dispositivos_possiveis()
    if not dispositivos:
        print("Não achei o dispositivo da impressora (/dev/usb/lp*).")
        print("A impressora está ligada e instalada?")
        return 1
    device = Path(_arg_value(argv, "--device") or dispositivos[0])
    print(
        f"\nLendo pela {device}"
        + (f"  (outras: {', '.join(str(d) for d in dispositivos[1:])})" if len(dispositivos) > 1 else "")
    )

    varreduras: list[dict[int, int]] = []
    for rotulo in ("FECHADA", "ABERTA"):
        input(f"\n  Deixe a gaveta {rotulo} e tecle Enter... ")
        lidos = _varre_status(lambda q: _ler_pino(device, query=q))
        if not lidos:
            byte, motivo = _ler_pino(device)
            print(f"  ✗ {motivo}")
            print("\n  Não dá para ler o estado da gaveta por este caminho.")
            print("  Isso NÃO é defeito: significa que o controle de gaveta aberta")
            print("  precisa ser físico (gaveta com alarme), não de software.\n")
            return 1
        varreduras.append(lidos)
        print("  respondeu: " + " · ".join(f"EOT{n}=0x{b:02x}" for n, b in sorted(lidos.items())))

    return _veredito_da_varredura(varreduras[0], varreduras[1])


def install(argv: list[str]) -> int:
    if not IS_WINDOWS and not shutil.which("lp"):
        print("erro: comando 'lp' não encontrado. Instale o CUPS.", file=sys.stderr)
        return 1

    rotulo = "impressoras instaladas" if IS_WINDOWS else "filas de impressão"
    queue = _arg_value(argv, "--queue")
    queues = list_queues()
    if not queue:
        if not queues:
            print(f"erro: nenhuma das {rotulo} encontrada. A impressora está instalada?", file=sys.stderr)
            return 1
        queue = _escolher_fila(queues, rotulo)
        if not queue:
            print("erro: nenhuma impressora escolhida.", file=sys.stderr)
            return 1
    if queue not in queues:
        print(f"erro: '{queue}' não está entre as {rotulo} deste computador.", file=sys.stderr)
        return 1

    server_url = _arg_value(argv, "--server-url")
    station_ref = _arg_value(argv, "--station") or _arg_value(argv, "--station-ref")
    agent_id = _arg_value(argv, "--agent-id")
    relay_token = _arg_value(argv, "--relay-token")
    pair_code = _arg_value(argv, "--pair")
    terminal_label = _arg_value(argv, "--terminal") or station_ref or "este terminal"
    if relay_token and pair_code:
        print("erro: use --pair OU --relay-token, nunca os dois.", file=sys.stderr)
        return 1

    # ⚠️ A reserva (relay) é um extra. Instalar a gaveta e a impressão NUNCA
    # depende dela: se a reserva não liga, o caminho local se instala do mesmo
    # jeito, a config do relay que já existia fica como estava, e o fim da
    # saída diz a causa exata. Antes, um segredo colado curto abortava tudo com
    # uma frase que falava da URL (DEV-2026-1508).
    relay_motivo = ""
    token_do_servidor = ""
    legacy_prompt = "--relay-token-prompt" in argv
    if any((server_url, station_ref, agent_id, relay_token, pair_code, legacy_prompt)):
        relay_token, relay_motivo, token_do_servidor = _credencial_do_relay(
            server_url, station_ref, agent_id, relay_token=relay_token, pair_code=pair_code, legacy_prompt=legacy_prompt
        )
        if relay_motivo:
            server_url = station_ref = agent_id = relay_token = ""

    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    migrate_legacy_config()

    target = INSTALL_DIR / "counter_agent.py"
    source = Path(__file__).resolve()
    if source != target.resolve():
        try:
            shutil.copyfile(source, target)
        except OSError as exc:
            print(f"erro: não consegui gravar {target} ({exc}).", file=sys.stderr)
            print("Nada mudou. Feche o que estiver usando esse arquivo e rode o instalador de novo.", file=sys.stderr)
            return 1
    if not IS_WINDOWS:
        target.chmod(0o755)

    # O token da gaveta: o da troca do código vence o do comando, que o Admin pode ter trocado (#5702).
    token = token_do_servidor or _arg_value(argv, "--token")
    origins = _arg_values(argv, "--origin")
    config, written = write_config(
        DEFAULT_CONFIG_PATH,
        queue=queue,
        origin="",
        origins=origins,
        token=token,
        server_url=server_url,
        station_ref=station_ref,
        agent_id=agent_id,
        relay_token=relay_token,
        token_source="pairing" if token_do_servidor else "",
    )
    # Com código, só o token do Admin vale: o gerado aqui (agora ou numa tentativa anterior) levaria 401.
    sem_token_do_admin = bool(pair_code) and config.get("token_source") == "generated"

    # Primeiro derruba o antigo, depois sobe o novo. Invertido, o novo tenta
    # subir com a porta ocupada, falha calado, e o instalador só descobre lá
    # embaixo, na conferência do `build` — com o operador achando que o agente
    # instalou.
    if IS_WINDOWS:
        _autostart_windows(target, int(config.get("port", 47811)))  # derruba os dois só depois de preparar
    else:
        stop_legacy_service()
        _autostart_macos(target) if IS_MACOS else _autostart_linux(target)

    print(f"\nAgente instalado em {target}")
    print(f"Versão {VERSION} (build {build_id()}). Confira na tela do Admin se é a atual.")
    if not config.get("allowed_origins"):
        print(
            "\naviso: sem --origin, pedidos de páginas do navegador serão recusados.\n"
            "       A linha de comando e o relay continuam disponíveis.\n"
            "       Pegue o comando completo no Admin: Terminais do PDV → este\n"
            "       terminal → Baixar o agente e ver como instalar."
        )
    if token:
        # Veio do Admin: o par já existe dos dois lados, nada a transcrever.
        print("Token recebido do Admin: nada a copiar de volta.")
    elif sem_token_do_admin:
        pass  # o aviso do token que não chegou vem no fim, depois de o agente estar no ar
    elif written:
        # Emergência: quem está no balcão sem acesso ao Admin. O Admin não tem
        # onde COLAR token — quem gera o par é ele. Então este aqui só faz o
        # agente subir; enquanto os dois lados não baterem, o PDV leva 401. Dizer
        # "cole no Admin" mandava a pessoa procurar um campo que não existe.
        print("\n  ┌─ TOKEN GERADO AQUI, sem o Admin ───────────────────────────")
        print("  │  O agente sobe, mas o PDV só abre quando os dois lados baterem.")
        print("  │  Com acesso ao Admin, reinstale com o comando de lá:")
        print("  │  Terminais do PDV → este terminal → Baixar o agente.")
        print("  │")
        print(f"  │  {config['token']}")
        print("  └─────────────────────────────────────────────────────────────")
    else:
        print(f"Config já existia em {DEFAULT_CONFIG_PATH}: token e fila preservados.")
    runner = "python" if IS_WINDOWS else "python3"
    print(f'\nTeste sem navegador:\n  {runner} "{target}" --kick')

    # ⚠️ Este bloco existe porque a versão anterior dizia "Agente instalado" sem
    # nunca ter conferido que o agente estava ouvindo. No Windows a tarefa
    # agendada nasceu quebrada, o serviço não subiu, e nada avisou: o `--kick`
    # da linha de comando é OUTRO processo e continuava funcionando, então o
    # defeito só apareceu no botão do PDV, depois, no balcão.
    #
    # Instalador que afirma o que não mediu é o mesmo pecado do health que
    # inventava `ready`. Agora ele bate na própria porta antes de dizer pronto.
    porta = config.get("port", 47811)
    saude = _wait_until_listening(config)

    if saude is None:
        print(
            f"\n✗ O agente NÃO está respondendo em http://127.0.0.1:{porta}/health.\n"
            "  O início automático não pegou. O kick pela linha de comando pode até\n"
            "  funcionar, mas o botão do PDV vai falhar até isto subir.\n"
            f'  Suba na mão para confirmar:  {runner} "{target}"\n'
            f"  E veja o motivo em:          {LOG_PATH}"
        )
        return 1

    # ⚠️ Responder não é ser. O bloco acima só sabia que ALGUÉM atende na porta —
    # e quem atendia era o processo ANTIGO, que nunca morreu e continuava segurando
    # o 47811. O instalador trocava o arquivo, dizia "pronto", e o balcão seguia com
    # a versão velha: o botão do PDV falhava com "rota desconhecida" e reinstalar
    # não adiantava, porque reinstalar era exatamente o que não estava pegando.
    #
    # A prova de identidade é o `build` (sha256 do próprio arquivo). Se o que atende
    # não for este arquivo, a instalação NÃO valeu — e dizer o contrário manda o
    # operador procurar defeito na impressora.
    esperado = build_id()
    rodando = str(saude.get("build") or "?")
    if rodando != esperado:
        print(
            f"\n✗ A instalação NÃO pegou: quem atende na porta {porta} é outra versão.\n"
            f"    versão que este arquivo instala: {esperado}\n"
            f"    versão que está no ar agora:     {rodando}\n\n"
            "  O processo antigo continua vivo e segurando a porta, então o novo\n"
            "  nem conseguiu subir. Enquanto isto durar, o PDV vai dizer que o\n"
            "  agente está desatualizado, e vai estar certo.\n\n"
            f"  Quem está na porta:  {_quem_ocupa_a_porta(porta)}\n"
            f"  Derrube e reinstale: {_comando_de_parada()}\n"
            f'                       {runner} "{target}" --install'
        )
        return 1

    print(f"\n✓ Agente {esperado} respondendo em http://127.0.0.1:{porta}/health")
    if sem_token_do_admin:  # dizer "a gaveta já funciona" seria mentira; o caminho é outro comando
        motivo = relay_motivo or "o servidor não mandou o token da gaveta (o servidor é anterior a este agente)"
        _avisa_token_que_nao_chegou(motivo, terminal_label)
        return 1
    estado = _desfecho_da_ligacao(
        pair_informado=bool(pair_code), relay_motivo=relay_motivo, reserva_no_config=bool(config.get("server_url"))
    )
    _diz_o_desfecho(estado, [f"impressora {queue}", "gaveta"], terminal_label, relay_motivo, bool(config.get("server_url")))
    return 0


#: A mesma frase do instalador .cmd (`shopman/backstage/projections/pos_agent.py`); o agente é um arquivo solto
#: no PC do balcão e não importa o servidor, então um teste trava as duas pontas juntas.
TABLETS_NAO_LIGADOS = "Tablets ainda NÃO ligados: faltou o código de ligação."


def _avisa_tablets_sem_ligacao(terminal_label: str) -> None:
    """Gaveta e impressão instaladas sem `--pair`: a pessoa sabe que os tablets não ligaram e como ligar."""
    print("\n  ┌─ OS TABLETS AINDA NÃO FORAM LIGADOS ────────────────────────")
    print(f"  │  {TABLETS_NAO_LIGADOS}")
    print("  │  Gere o comando completo no Admin e rode aqui:")
    print(f"  │  Admin › Caixa › Terminais › {terminal_label} › Baixar o agente e ver como instalar")
    print("  └─────────────────────────────────────────────────────────────")


class Desfecho(NamedTuple):
    """O que a tela diz de cada estado da ligação dos tablets: a linha do fim e o aviso dos tablets.

    A causa exata de a reserva não ter ligado (`relay_motivo`) vem sempre abaixo, quando existe.
    """

    linha: str  #: "✓ Ligado" só onde a reserva ligou; nos outros, só o que foi instalado
    aviso_tablets: bool  #: "Tablets ainda NÃO ligados: faltou o código de ligação."


#: Estado → frase, a fonte única da tela. "Ligado" só em `ligada_agora` e `ja_estava_ligada`.
DESFECHOS: dict[str, Desfecho] = {
    "ligada_agora": Desfecho("✓ Ligado: {itens} · Reserva ligada ({terminal})", False),
    "ja_estava_ligada": Desfecho("✓ Ligado: {itens} · Reserva já configurada aqui ({terminal})", False),
    "sem_codigo": Desfecho("✓ Gaveta e impressão instaladas: {itens}", True),
    "codigo_recusado": Desfecho("✓ Gaveta e impressão instaladas: {itens}", False),
    "relay_falhou": Desfecho("✓ Gaveta e impressão instaladas: {itens}", False),
}

#: (`--pair` informado, houve motivo de a reserva não ligar, havia reserva no config) → estado. Toda combinação
#: tem linha: sem `else` genérico, e o teste de aceite confere o produto cartesiano inteiro.
_DESFECHO_POR_FATOS: dict[tuple[bool, bool, bool], str] = {
    (True, False, False): "ligada_agora",
    (True, False, True): "ligada_agora",
    (True, True, False): "codigo_recusado",
    (True, True, True): "codigo_recusado",
    (False, False, True): "ja_estava_ligada",
    (False, False, False): "sem_codigo",
    (False, True, False): "sem_codigo",  # dados parciais do relay sem o código: a causa é o código que faltou
    (False, True, True): "relay_falhou",
}


def _desfecho_da_ligacao(*, pair_informado: bool, relay_motivo: str, reserva_no_config: bool) -> str:
    """Função pura: o estado da ligação dos tablets, calculado uma vez depois da tentativa."""
    return _DESFECHO_POR_FATOS[(pair_informado, bool(relay_motivo), reserva_no_config)]


def _diz_o_desfecho(estado: str, itens: list[str], terminal_label: str, relay_motivo: str, reserva_no_config: bool) -> None:
    desfecho = DESFECHOS[estado]
    print(desfecho.linha.format(itens=" · ".join(itens), terminal=terminal_label))
    if desfecho.aviso_tablets:
        _avisa_tablets_sem_ligacao(terminal_label)
    if relay_motivo:
        _avisa_reserva_desligada(relay_motivo, terminal_label, ja_tinha=reserva_no_config)


def _avisa_reserva_desligada(motivo: str, terminal_label: str, *, ja_tinha: bool) -> None:
    """A gaveta e a impressão já funcionam; a reserva não, e a pessoa sabe por quê e onde agir."""
    print("\n  ┌─ A RESERVA NÃO LIGOU ───────────────────────────────────────")
    print("  │  A gaveta e a impressão já funcionam neste PC.")
    print(f"  │  A reserva não ligou porque {motivo}.")
    if ja_tinha:
        print("  │  A reserva que já estava configurada aqui segue como estava.")
    if motivo.startswith(SEM_REDE):
        # O código não foi gasto: o mesmo comando serve enquanto valer.
        print("  │  Com a internet de volta, rode o mesmo comando de novo. Se já")
        print("  │  passaram 10 minutos desde que ele foi gerado, gere outro no Admin:")
    else:
        print("  │  Gere outro comando no Admin e rode aqui:")
    print(f"  │  Admin › Caixa › Terminais › {terminal_label} › Baixar o agente e ver como instalar")
    print("  └─────────────────────────────────────────────────────────────")


def _avisa_token_que_nao_chegou(motivo: str, terminal_label: str) -> None:
    """PC novo: o token da gaveta vinha com o código, e a troca não deu certo."""
    print("\n  ┌─ O PDV AINDA NÃO ABRE A GAVETA NEM IMPRIME AQUI ────────────")
    print("  │  O agente está no ar, mas o token da gaveta vem com o código do")
    print(f"  │  comando, e ele não chegou porque {motivo}.")
    print("  │  Gere outro comando no Admin e rode aqui:")
    print(f"  │  Admin › Caixa › Terminais › {terminal_label} › Baixar o agente e ver como instalar")
    print("  └─────────────────────────────────────────────────────────────")


def _credencial_do_relay(
    server_url: str, station_ref: str, agent_id: str, *, relay_token: str, pair_code: str, legacy_prompt: bool
) -> tuple[str, str, str]:
    """``(credencial da reserva, causa de não haver uma, token da gaveta que veio do servidor)``."""
    problema = _problema_do_relay(server_url, station_ref, agent_id)
    if problema:
        return "", problema, ""
    if legacy_prompt:
        return "", "este comando é antigo: ele pedia para colar o segredo, e o comando novo não pede nada", ""
    if pair_code:
        print("\nLigando a reserva: trocando o código do comando pela credencial...")
        return _trocar_codigo(server_url, station_ref, pair_code)
    if not relay_token:
        return "", "faltou o código de pareamento no comando", ""
    if len(relay_token) < 16:
        return "", f"a credencial do --relay-token tem {len(relay_token)} caracteres, e a certa tem mais de 16", ""
    return relay_token, "", ""


def _problema_do_relay(server_url: str, station_ref: str, agent_id: str) -> str:
    """Uma causa por frase. Vazio quando endereço e estação estão certos."""
    if not server_url:
        return "faltou o endereço do servidor (--server-url) no comando"
    parsed = urllib.parse.urlparse(server_url)
    if parsed.scheme != "https" or not parsed.netloc:
        return f"o endereço do servidor precisa começar com https:// (veio {server_url})"
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return "o endereço do servidor não pode levar usuário, senha, ? ou #"
    if not station_ref:
        return "faltou a estação (--station) no comando"
    if len(station_ref) > 80 or len(agent_id) > 120 or any(c not in _IDENTITY_CHARS for c in station_ref + agent_id):
        return f"a estação '{station_ref}' tem caracteres que o servidor não aceita"
    return ""


#: Começo da causa "sem rede": o código não foi gasto e o mesmo comando serve de novo.
SEM_REDE = "este PC não alcançou"

#: O instalador troca aqui o código de uma vez pela credencial do relay.
RELAY_PAIR_PATH = "/api/v1/backstage/print-agent/pair/"

_RECUSA_DO_PAREAMENTO = {
    "pairing_expired": "o código do comando passou da validade de 10 minutos",
    "pairing_used": "o código do comando já foi usado (cada código vale uma vez)",
    "pairing_replaced": "um comando mais novo foi gerado depois deste",
    "pairing_unknown": "o servidor não reconhece este código para este terminal",
    "pairing_rate_limited": "houve tentativas demais deste endereço; espere um minuto",
    "terminal_inactive": "este terminal está desativado no Admin",
}


def _trocar_codigo(server_url: str, station_ref: str, code: str, *, timeout: float = 15.0) -> tuple[str, str, str]:
    """Troca o código. ``(credencial, "", token da gaveta)`` ou ``("", causa, "")``.

    O token da gaveta vem junto desde o #5702 (servidor anterior não o manda: fica vazio).
    """
    body = json.dumps({"code": code, "station": station_ref}).encode("utf-8")
    request = urllib.request.Request(
        server_url.rstrip("/") + RELAY_PAIR_PATH,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"nelson-counter-agent/{VERSION} ({build_id()})",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRelayRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            answer = json.loads(response.read(64 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            refused = json.loads(exc.read(64 * 1024).decode("utf-8"))
        except (OSError, ValueError):  # silêncio-deliberado: corpo ilegível vira a recusa genérica com o HTTP
            refused = {}
        refused = refused if isinstance(refused, dict) else {}
        error = refused.get("error")
        code_name = str(error.get("code") or "") if isinstance(error, dict) else ""
        if code_name in _RECUSA_DO_PAREAMENTO:
            return "", _RECUSA_DO_PAREAMENTO[code_name], ""
        detail = str(refused.get("detail") or "").strip()
        return "", f"o servidor recusou (HTTP {exc.code}){': ' + detail if detail else ''}", ""
    except (urllib.error.URLError, TimeoutError, OSError):
        host = urllib.parse.urlparse(server_url).netloc
        return "", f"{SEM_REDE} {host}: confira a internet daqui", ""
    except ValueError:
        return "", "o servidor respondeu algo que não é a credencial", ""
    answer = answer if isinstance(answer, dict) else {}
    token = str(answer.get("relay_token") or "")
    if len(token) < 16:
        return "", "o servidor respondeu sem a credencial", ""
    gaveta = str(answer.get("agent_token") or "")
    return token, "", gaveta if len(gaveta) >= 16 else ""


def _quem_ocupa_a_porta(porta: int) -> str:
    """PID que segura a porta, para o diagnóstico não parar em 'algo está lá'."""
    if IS_WINDOWS:
        pids = _windows_listener_pids(porta)
        if not pids:
            return f"não identificado (tente: netstat -ano | findstr :{porta})"
        return ", ".join(f"PID {pid} ({_programa_do_pid(pid)})" for pid in pids)
    try:
        pids = subprocess.run(["lsof", "-ti", f":{porta}"], capture_output=True, text=True, check=False).stdout.split()
    except OSError:  # silêncio-deliberado: sem lsof, a frase manda olhar à mão
        pids = []
    return f"PID {', '.join(pids)}" if pids else f"não identificado (tente: lsof -i :{porta})"


def _programa_do_pid(pid: str) -> str:
    """O executável do PID, pelo ``tasklist`` (Windows)."""
    try:
        achado = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, check=False)
    except OSError:  # silêncio-deliberado: sem tasklist o PID já diz onde olhar
        return "programa não identificado"
    linhas = list(csv.reader((achado.stdout or b"").decode("utf-8", "replace").splitlines()))
    nome = linhas[0][0].strip() if linhas and linhas[0] else ""
    return nome if nome.lower().endswith(".exe") else "programa não identificado"  # o PID pode ter saído: "INFO: ..."


def _comando_de_parada() -> str:
    if sys.platform.startswith("linux"):
        return f"systemctl --user stop {SERVICE_NAME}"
    if sys.platform == "darwin":
        return f"launchctl bootout gui/$(id -u)/{LAUNCH_AGENT_LABEL}"
    if os.name == "nt":
        return f'schtasks /end /tn "{WINDOWS_TASK_NAME}"'
    return "encerre o processo acima"


def _wait_until_listening(config: dict, *, seconds: int = 10) -> dict | None:
    """Devolve o corpo do `/health`, ou ``None`` se ninguém atender a tempo.

    Devolve o CORPO, não um booleano, porque quem chama precisa saber **quem**
    atendeu — o `build` é a única prova de que o processo no ar é este arquivo.
    """
    import time
    import urllib.error
    import urllib.request

    url = f"http://127.0.0.1:{config.get('port', 47811)}/health"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError):  # silêncio-deliberado: probe repete até o prazo
            pass
        time.sleep(0.5)
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    log_file = _arg_value(argv, "--log-file")
    handlers = None
    if log_file:
        # No Linux o journald captura o stdout; no macOS (launchd) e no Windows
        # (`pythonw`, sem console) ele iria para o nada. Um arquivo devolve a
        # trilha física das aberturas nos três sistemas.
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers = [logging.FileHandler(log_file, encoding="utf-8")]
    logging.basicConfig(
        level=logging.DEBUG if "--verbose" in argv else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )
    if "--install" in argv:
        return install(argv)
    if "--doctor" in argv:
        return doctor()
    if "--drawer-status" in argv:
        return drawer_status(argv)
    config = AgentConfig.load(DEFAULT_CONFIG_PATH)
    if "--kick" in argv:
        # Teste de bancada sem navegador: prova o caminho até o spooler.
        job = send_raw(kick_bytes(), queue=config.queue, title="gaveta:cli")
        print(f"kick enviado para {config.queue} (job {job or '-'})")
        return 0
    if "--test-print" in argv:
        # O papel responde o que ninguém sabe de cabeça: qual página de código
        # acerta os acentos, quantas colunas cabem, e se o QR é nativo.
        job = send_raw(test_print_bytes(), queue=config.queue, title="teste-impressao")
        print(f"página de teste enviada para {config.queue} (job {job or '-'})")
        print("Olhe o papel: 1) qual linha acentuada saiu certa  2) a régua coube  3) o QR apareceu")
        return 0
    serve(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
