from __future__ import annotations

import ast
import asyncio
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ton_core import Address, NetworkGlobalID, SendMode, TextCommentBody, WalletV4Config, to_amount, to_nano
from tonutils.clients import ToncenterClient
from tonutils.contracts import WalletV4R2


DEFAULT_DATA_DIR = Path("data")
DEFAULT_MASTER_SEED_FILE = Path("phrases.py")
DEFAULT_SUBWALLET_ID = 698983191
NANOTONS_PER_TON = 1_000_000_000


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def load_master_seed(seed_file: Path = DEFAULT_MASTER_SEED_FILE) -> str:
    env_seed = os.getenv("TON_MASTER_SEED")
    if env_seed:
        return env_seed.strip()

    source = seed_file.read_text(encoding="utf-8")
    module = ast.parse(source)
    for node in module.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "TON_SEED"
        ):
            value = ast.literal_eval(node.value)
            if not isinstance(value, str):
                raise ValueError("TON_SEED must be a string.")
            return value.strip()

    raise RuntimeError("TON master seed not found in TON_MASTER_SEED or phrases.py.")


def amount_to_nano(amount: int | float | str | Decimal) -> int:
    if isinstance(amount, Decimal):
        return to_nano(str(amount))
    return to_nano(amount)


def nano_to_ton_string(value: int, precision: int = 9) -> str:
    return str(to_amount(value, precision=precision))


def address_to_str(address: Any, *, bounceable: bool = False) -> str | None:
    if address is None:
        return None
    if hasattr(address, "to_str"):
        try:
            return address.to_str(is_bounceable=bounceable)
        except TypeError:
            try:
                return address.to_str(False, True, bounceable, False)
            except TypeError:
                pass
    return str(address)


def text_comment_from_body(body: Any) -> str | None:
    try:
        cs = body.begin_parse()
        if cs.remaining_bits < 32:
            return None
        op_code = cs.load_uint(32)
        if op_code != 0:
            return None
        return cs.load_snake_string()
    except Exception:
        return None


def tx_hash(tx: Any) -> str | None:
    cell = getattr(tx, "cell", None)
    if cell is None:
        return None
    value = getattr(cell, "hash", None)
    if isinstance(value, bytes):
        return value.hex()
    if callable(getattr(cell, "get_hash", None)):
        return cell.get_hash().hex()
    return None


@dataclass(frozen=True)
class WalletRef:
    index: int
    subwallet_id: int
    address: str
    bounceable_address: str
    public_key_hex: str
    private_key_hex: str
    derivation: str


class JsonStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.data_dir / name

    def read(self, name: str, default: Any) -> Any:
        path = self.path(name)
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, name: str, payload: Any) -> None:
        path = self.path(name)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")

    def append(self, name: str, entry: dict[str, Any]) -> None:
        payload = self.read(name, [])
        if not isinstance(payload, list):
            payload = []
        payload.append(entry)
        self.write(name, payload)


class TonTestnetWalletLibrary:
    def __init__(
        self,
        master_seed: str | None = None,
        data_dir: Path | str = DEFAULT_DATA_DIR,
        *,
        timeout: float = 25.0,
        rps_limit: int = 1,
        rps_period: float = 1.4,
    ) -> None:
        self.master_seed = master_seed or load_master_seed()
        self.master_words = self.master_seed.strip().lower().split()
        self.data_dir = Path(data_dir)
        self.store = JsonStore(self.data_dir)
        self.run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        self.client = ToncenterClient(
            NetworkGlobalID.TESTNET,
            timeout=timeout,
            rps_limit=rps_limit,
            rps_period=rps_period,
        )

    async def __aenter__(self) -> "TonTestnetWalletLibrary":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        await self.client.connect()
        self.log_action("connect", {"network": "TON_TESTNET"})

    async def close(self) -> None:
        await self.client.close()
        self.log_action("close", {"network": "TON_TESTNET"})

    def log_action(self, action: str, details: dict[str, Any] | None = None, status: str = "ok") -> None:
        self.store.append(
            "actions.json",
            {
                "run_id": self.run_id,
                "timestamp": utc_now(),
                "action": action,
                "status": status,
                "details": details or {},
            },
        )

    def wallet_config(self, index: int) -> WalletV4Config:
        if index < 0:
            raise ValueError("Wallet index must be >= 0.")
        return WalletV4Config(subwallet_id=DEFAULT_SUBWALLET_ID + index)

    def wallet_from_index(self, index: int) -> tuple[Any, Any, Any, list[str]]:
        config = self.wallet_config(index)
        return WalletV4R2.from_mnemonic(self.client, self.master_words, config=config)

    def wallet_ref(self, index: int) -> WalletRef:
        wallet, public_key, private_key, _ = self.wallet_from_index(index)
        return WalletRef(
            index=index,
            subwallet_id=DEFAULT_SUBWALLET_ID + index,
            address=wallet.address.to_str(is_bounceable=False),
            bounceable_address=wallet.address.to_str(is_bounceable=True),
            public_key_hex=public_key.as_hex,
            private_key_hex=private_key.as_hex,
            derivation="wallet_v4r2_master_mnemonic_subwallet_id",
        )

    def resolve_wallet_ref(self, wallet: int | str | dict[str, Any] | WalletRef) -> WalletRef | None:
        if isinstance(wallet, WalletRef):
            return wallet
        if isinstance(wallet, int):
            return self.wallet_ref(wallet)
        if isinstance(wallet, dict) and "index" in wallet:
            return self.wallet_ref(int(wallet["index"]))
        return None

    def resolve_address(self, wallet: int | str | dict[str, Any] | WalletRef) -> str:
        ref = self.resolve_wallet_ref(wallet)
        if ref is not None:
            return ref.address
        if isinstance(wallet, dict) and "address" in wallet:
            return str(wallet["address"])
        return str(wallet)

    def create_seed_phrase(self) -> dict[str, Any]:
        wallet, public_key, private_key, mnemonic = WalletV4R2.create(self.client, mnemonic_length=24)
        payload = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "mnemonic": mnemonic,
            "address": wallet.address.to_str(is_bounceable=False),
            "bounceable_address": wallet.address.to_str(is_bounceable=True),
            "public_key_hex": public_key.as_hex,
            "private_key_hex": private_key.as_hex,
            "network": "TON_TESTNET",
            "wallet_version": "WalletV4R2",
        }
        self.store.write("generated_seed.json", payload)
        self.log_action("create_seed_phrase", {"address": payload["address"]})
        return payload

    def create_temp_address(self, index: int) -> dict[str, Any]:
        ref = self.wallet_ref(index)
        wallet_entry = asdict(ref) | {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "network": "TON_TESTNET",
            "wallet_version": "WalletV4R2",
        }
        wallets = self.store.read("wallets.json", [])
        wallets.append(wallet_entry)
        self.store.write("wallets.json", wallets)
        self.log_action("create_temp_address", {"index": index, "address": ref.address})
        return wallet_entry

    def get_wallet_address(self, index: int) -> str:
        ref = self.wallet_ref(index)
        self.log_action("get_wallet_address", {"index": index, "address": ref.address})
        return ref.address

    def get_private_key(self, index: int) -> str:
        ref = self.wallet_ref(index)
        self.log_action("get_private_key", {"index": index, "subwallet_id": ref.subwallet_id})
        return ref.private_key_hex

    async def balance(self, wallet_address: int | str | dict[str, Any] | WalletRef) -> dict[str, Any]:
        address = self.resolve_address(wallet_address)
        target = await WalletV4R2.from_address(self.client, Address(address))
        result = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "address": target.address.to_str(is_bounceable=False),
            "bounceable_address": target.address.to_str(is_bounceable=True),
            "balance_nano": target.balance,
            "balance_ton": nano_to_ton_string(target.balance),
            "state": str(target.state),
            "last_transaction_lt": target.last_transaction_lt,
            "last_transaction_hash": target.last_transaction_hash,
        }
        self.store.append("balances.json", result)
        self.log_action("balance", {"address": result["address"], "balance_nano": target.balance})
        return result

    async def transaction_history(
        self,
        wallet_address: int | str | dict[str, Any] | WalletRef,
        limit: int = 20,
    ) -> dict[str, Any]:
        address = self.resolve_address(wallet_address)
        target = await WalletV4R2.from_address(self.client, Address(address))
        transactions = await target.get_transactions(limit=limit)
        serialized = [self.serialize_transaction(tx) for tx in transactions]
        result = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "address": target.address.to_str(is_bounceable=False),
            "limit": limit,
            "count": len(serialized),
            "transactions": serialized,
        }
        self.store.append("transaction_history.json", result)
        self.log_action("transaction_history", {"address": result["address"], "count": len(serialized)})
        return result

    def serialize_message(self, message: Any) -> dict[str, Any] | None:
        if message is None:
            return None
        info = getattr(message, "info", None)
        value_nano = getattr(info, "value_coins", None)
        result = {
            "kind": type(info).__name__ if info is not None else None,
            "src": address_to_str(getattr(info, "src", None), bounceable=False),
            "dest": address_to_str(getattr(info, "dest", None), bounceable=False),
            "value_nano": value_nano,
            "value_ton": nano_to_ton_string(value_nano) if isinstance(value_nano, int) else None,
            "created_lt": getattr(info, "created_lt", None),
            "created_at": getattr(info, "created_at", None),
            "comment": text_comment_from_body(getattr(message, "body", None)),
        }
        return result

    def serialize_transaction(self, tx: Any) -> dict[str, Any]:
        fees = getattr(getattr(tx, "total_fees", None), "grams", None)
        return {
            "hash": tx_hash(tx),
            "lt": getattr(tx, "lt", None),
            "timestamp": getattr(tx, "now", None),
            "account_addr_hex": getattr(tx, "account_addr_hex", None),
            "prev_trans_lt": getattr(tx, "prev_trans_lt", None),
            "prev_trans_hash": getattr(tx, "prev_trans_hash", b"").hex()
            if isinstance(getattr(tx, "prev_trans_hash", None), bytes)
            else None,
            "outmsg_cnt": getattr(tx, "outmsg_cnt", None),
            "total_fees_nano": fees,
            "total_fees_ton": nano_to_ton_string(fees) if isinstance(fees, int) else None,
            "orig_status": str(getattr(tx, "orig_status", None)),
            "end_status": str(getattr(tx, "end_status", None)),
            "in_msg": self.serialize_message(getattr(tx, "in_msg", None)),
            "out_msgs": [self.serialize_message(msg) for msg in getattr(tx, "out_msgs", [])],
        }

    async def newest_transaction_after(
        self,
        wallet_address: int | str | dict[str, Any] | WalletRef,
        after_lt: int | None,
        *,
        timeout_seconds: int = 120,
        poll_seconds: float = 4.0,
    ) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            history = await self.transaction_history(wallet_address, limit=10)
            for tx in history["transactions"]:
                lt = tx.get("lt")
                if lt is not None and (after_lt is None or lt > after_lt):
                    return tx
            await asyncio.sleep(poll_seconds)
        return None

    async def monitor(
        self,
        wallet_address: int | str | dict[str, Any] | WalletRef,
        expected_amount: int | float | str | Decimal,
        timeout_seconds: int,
        *,
        after_lt: int | None = None,
        expected_comment: str | None = None,
    ) -> dict[str, Any]:
        address = self.resolve_address(wallet_address)
        expected_nano = amount_to_nano(expected_amount)
        deadline = time.monotonic() + timeout_seconds
        attempts = 0

        while time.monotonic() < deadline:
            attempts += 1
            history = await self.transaction_history(address, limit=20)
            for tx in history["transactions"]:
                lt = tx.get("lt")
                if lt is None or (after_lt is not None and lt <= after_lt):
                    continue
                in_msg = tx.get("in_msg") or {}
                value = in_msg.get("value_nano") or 0
                comment_matches = expected_comment is None or in_msg.get("comment") == expected_comment
                if value >= expected_nano and comment_matches:
                    result = {
                        "run_id": self.run_id,
                        "timestamp": utc_now(),
                        "address": address,
                        "expected_amount_nano": expected_nano,
                        "expected_amount_ton": nano_to_ton_string(expected_nano),
                        "timeout_seconds": timeout_seconds,
                        "attempts": attempts,
                        "detected": True,
                        "transaction": tx,
                    }
                    self.store.append("monitoring.json", result)
                    self.log_action("monitor", {"address": address, "detected": True, "lt": lt})
                    return result
            await asyncio.sleep(4)

        result = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "address": address,
            "expected_amount_nano": expected_nano,
            "expected_amount_ton": nano_to_ton_string(expected_nano),
            "timeout_seconds": timeout_seconds,
            "attempts": attempts,
            "detected": False,
            "transaction": None,
        }
        self.store.append("monitoring.json", result)
        self.log_action("monitor", {"address": address, "detected": False}, status="failed")
        return result

    async def payment(
        self,
        from_wallet: int | str | dict[str, Any] | WalletRef,
        to_wallet: int | str | dict[str, Any] | WalletRef,
        amount: int | float | str | Decimal,
        *,
        comment: str | None = None,
        timeout_seconds: int = 150,
    ) -> dict[str, Any]:
        from_ref = self.resolve_wallet_ref(from_wallet)
        if from_ref is None:
            raise ValueError("from_wallet must be a wallet index, WalletRef, or dict with index.")

        to_address = self.resolve_address(to_wallet)
        amount_nano = amount_to_nano(amount)
        comment = comment or f"tonlib:{self.run_id}:{uuid.uuid4().hex[:10]}"

        before_from = await self.balance(from_ref.address)
        before_to = await self.balance(to_address)

        wallet, _, _, _ = self.wallet_from_index(from_ref.index)
        self.log_action(
            "payment_broadcast_start",
            {
                "from_index": from_ref.index,
                "from_address": from_ref.address,
                "to_address": to_address,
                "amount_nano": amount_nano,
                "comment": comment,
            },
        )
        external_message = await wallet.transfer(
            destination=to_address,
            amount=amount_nano,
            body=comment,
            bounce=False,
        )

        sender_tx = await self.newest_transaction_after(
            from_ref.address,
            before_from["last_transaction_lt"],
            timeout_seconds=timeout_seconds,
        )
        recipient_monitor = await self.monitor(
            to_address,
            amount,
            timeout_seconds,
            after_lt=before_to["last_transaction_lt"],
            expected_comment=comment,
        )
        after_from = await self.balance(from_ref.address)
        after_to = await self.balance(to_address)

        result = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "type": "payment",
            "from_index": from_ref.index,
            "from_address": from_ref.address,
            "to_address": to_address,
            "amount_nano": amount_nano,
            "amount_ton": nano_to_ton_string(amount_nano),
            "comment": comment,
            "broadcast_external_message_hash": external_message.normalized_hash,
            "sender_transaction_hash": sender_tx.get("hash") if sender_tx else None,
            "sender_transaction_lt": sender_tx.get("lt") if sender_tx else None,
            "recipient_detected": recipient_monitor["detected"],
            "recipient_transaction_hash": (recipient_monitor["transaction"] or {}).get("hash"),
            "recipient_transaction_lt": (recipient_monitor["transaction"] or {}).get("lt"),
            "before_from_balance_nano": before_from["balance_nano"],
            "after_from_balance_nano": after_from["balance_nano"],
            "before_to_balance_nano": before_to["balance_nano"],
            "after_to_balance_nano": after_to["balance_nano"],
            "status": "confirmed" if sender_tx and recipient_monitor["detected"] else "broadcast_only",
        }
        self.store.append("transactions.json", result)
        self.log_action("payment", {"status": result["status"], "sender_hash": result["sender_transaction_hash"]})
        return result

    async def sweep(
        self,
        from_wallet: int | str | dict[str, Any] | WalletRef,
        to_wallet: int | str | dict[str, Any] | WalletRef,
        *,
        timeout_seconds: int = 150,
    ) -> dict[str, Any]:
        from_ref = self.resolve_wallet_ref(from_wallet)
        if from_ref is None:
            raise ValueError("from_wallet must be a wallet index, WalletRef, or dict with index.")
        to_address = self.resolve_address(to_wallet)
        before_from = await self.balance(from_ref.address)
        before_to = await self.balance(to_address)
        if before_from["balance_nano"] <= 0:
            raise RuntimeError(f"Wallet {from_ref.address} has no funds to sweep.")

        wallet, _, _, _ = self.wallet_from_index(from_ref.index)
        send_mode = (
            SendMode.CARRY_ALL_REMAINING_BALANCE
            | SendMode.PAY_GAS_SEPARATELY
            | SendMode.IGNORE_ERRORS
        )
        comment = f"sweep:{self.run_id}:{uuid.uuid4().hex[:10]}"
        self.log_action(
            "sweep_broadcast_start",
            {
                "from_index": from_ref.index,
                "from_address": from_ref.address,
                "to_address": to_address,
                "send_mode": int(send_mode),
                "comment": comment,
            },
        )
        external_message = await wallet.transfer(
            destination=to_address,
            amount=1,
            body=comment,
            bounce=False,
            send_mode=send_mode,
        )

        sender_tx = await self.newest_transaction_after(
            from_ref.address,
            before_from["last_transaction_lt"],
            timeout_seconds=timeout_seconds,
        )
        after_from = await self.balance(from_ref.address)
        after_to = await self.balance(to_address)

        result = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "type": "sweep",
            "from_index": from_ref.index,
            "from_address": from_ref.address,
            "to_address": to_address,
            "send_mode": int(send_mode),
            "comment": comment,
            "broadcast_external_message_hash": external_message.normalized_hash,
            "sender_transaction_hash": sender_tx.get("hash") if sender_tx else None,
            "sender_transaction_lt": sender_tx.get("lt") if sender_tx else None,
            "before_from_balance_nano": before_from["balance_nano"],
            "after_from_balance_nano": after_from["balance_nano"],
            "before_to_balance_nano": before_to["balance_nano"],
            "after_to_balance_nano": after_to["balance_nano"],
            "swept_nano_observed": max(0, after_to["balance_nano"] - before_to["balance_nano"]),
            "status": "confirmed" if sender_tx else "broadcast_only",
        }
        self.store.append("transactions.json", result)
        self.log_action("sweep", {"status": result["status"], "sender_hash": result["sender_transaction_hash"]})
        return result

    def validate_address(self, wallet_address: str) -> dict[str, Any]:
        try:
            address = Address(wallet_address)
            result = {
                "run_id": self.run_id,
                "timestamp": utc_now(),
                "input": wallet_address,
                "valid": True,
                "normalized_non_bounceable": address.to_str(is_bounceable=False),
                "normalized_bounceable": address.to_str(is_bounceable=True),
            }
        except Exception as exc:
            result = {
                "run_id": self.run_id,
                "timestamp": utc_now(),
                "input": wallet_address,
                "valid": False,
                "error": str(exc),
            }
        self.store.append("address_validation.json", result)
        self.log_action("validate_address", {"input": wallet_address, "valid": result["valid"]})
        return result


_default_library: TonTestnetWalletLibrary | None = None


def _lib() -> TonTestnetWalletLibrary:
    global _default_library
    if _default_library is None:
        _default_library = TonTestnetWalletLibrary()
    return _default_library


def create_seed_phrase() -> dict[str, Any]:
    return _lib().create_seed_phrase()


def create_temp_address(index: int) -> dict[str, Any]:
    return _lib().create_temp_address(index)


def get_wallet_address(index: int) -> str:
    return _lib().get_wallet_address(index)


def get_private_key(index: int) -> str:
    return _lib().get_private_key(index)


def validate_address(wallet_address: str) -> dict[str, Any]:
    return _lib().validate_address(wallet_address)


async def balance(wallet_address: int | str | dict[str, Any] | WalletRef) -> dict[str, Any]:
    return await _lib().balance(wallet_address)


async def payment(
    from_wallet: int | str | dict[str, Any] | WalletRef,
    to_wallet: int | str | dict[str, Any] | WalletRef,
    amount: int | float | str | Decimal,
) -> dict[str, Any]:
    return await _lib().payment(from_wallet, to_wallet, amount)


async def monitor(
    wallet_address: int | str | dict[str, Any] | WalletRef,
    expected_amount: int | float | str | Decimal,
    timeout_seconds: int,
) -> dict[str, Any]:
    return await _lib().monitor(wallet_address, expected_amount, timeout_seconds)


async def sweep(
    from_wallet: int | str | dict[str, Any] | WalletRef,
    to_wallet: int | str | dict[str, Any] | WalletRef,
) -> dict[str, Any]:
    return await _lib().sweep(from_wallet, to_wallet)


async def transaction_history(wallet_address: int | str | dict[str, Any] | WalletRef) -> dict[str, Any]:
    return await _lib().transaction_history(wallet_address)
