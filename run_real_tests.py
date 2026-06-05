from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from ton_wallet_library import TonTestnetWalletLibrary, amount_to_nano, utc_now


DATA_DIR = Path("data")
LOG_DIR = Path("logs")


class TestRecorder:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.results: list[dict[str, Any]] = []
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.log_path = LOG_DIR / f"test_run_{run_id}.log"

    def log(self, message: str) -> None:
        line = f"{utc_now()} {message}"
        print(line)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def record(self, name: str, passed: bool, details: dict[str, Any] | None = None) -> None:
        entry = {
            "run_id": self.run_id,
            "timestamp": utc_now(),
            "test": name,
            "passed": passed,
            "details": details or {},
        }
        self.results.append(entry)
        status = "PASS" if passed else "FAIL"
        self.log(f"{status} {name} {json.dumps(details or {}, sort_keys=True)}")

    def write_results(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path = DATA_DIR / "test_results.json"
        path.write_text(json.dumps(self.results, indent=2, sort_keys=True), encoding="utf-8")


def is_hex_hash(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value.lower())


async def run() -> int:
    async with TonTestnetWalletLibrary(data_dir=DATA_DIR) as lib:
        recorder = TestRecorder(lib.run_id)
        recorder.log("Starting TON Testnet real-chain validation run.")

        generated = lib.create_seed_phrase()
        recorder.record(
            "create_seed_phrase",
            len(generated["mnemonic"]) == 24 and generated["address"].startswith("UQ"),
            {"address": generated["address"], "word_count": len(generated["mnemonic"])},
        )

        wallets = [lib.create_temp_address(index) for index in range(4)]
        recorder.record(
            "create_multiple_derived_wallets",
            len({wallet["address"] for wallet in wallets}) == 4,
            {"addresses": [wallet["address"] for wallet in wallets]},
        )

        private_key = lib.get_private_key(1)
        recorder.record(
            "get_private_key",
            isinstance(private_key, str) and len(private_key) == 64,
            {"index": 1, "private_key_hex_length": len(private_key)},
        )

        wallet0_address = lib.get_wallet_address(0)
        wallet1_address = lib.get_wallet_address(1)
        wallet2_address = lib.get_wallet_address(2)

        valid_result = lib.validate_address(wallet0_address)
        invalid_result = lib.validate_address("not-a-ton-address")
        recorder.record(
            "validate_address",
            valid_result["valid"] is True and invalid_result["valid"] is False,
            {"valid_address": wallet0_address, "invalid_error": invalid_result.get("error")},
        )

        root_balance = await lib.balance(wallet0_address)
        recorder.record(
            "balance_funded_root",
            root_balance["balance_nano"] >= amount_to_nano("0.50"),
            {"balance_ton": root_balance["balance_ton"], "state": root_balance["state"]},
        )

        recorder.log("Funding derived wallet index 1.")
        fund_1 = await lib.payment(0, 1, Decimal("0.150000000"), comment=f"fund-1:{lib.run_id}")
        recorder.record(
            "payment_root_to_derived_1",
            fund_1["status"] == "confirmed"
            and is_hex_hash(fund_1["sender_transaction_hash"])
            and is_hex_hash(fund_1["recipient_transaction_hash"]),
            {
                "sender_transaction_hash": fund_1["sender_transaction_hash"],
                "recipient_transaction_hash": fund_1["recipient_transaction_hash"],
            },
        )

        recorder.log("Funding derived wallet index 2.")
        fund_2 = await lib.payment(0, 2, Decimal("0.020000000"), comment=f"fund-2:{lib.run_id}")
        recorder.record(
            "payment_root_to_derived_2",
            fund_2["status"] == "confirmed"
            and is_hex_hash(fund_2["sender_transaction_hash"])
            and is_hex_hash(fund_2["recipient_transaction_hash"]),
            {
                "sender_transaction_hash": fund_2["sender_transaction_hash"],
                "recipient_transaction_hash": fund_2["recipient_transaction_hash"],
            },
        )

        before_1 = await lib.balance(wallet1_address)
        before_2 = await lib.balance(wallet2_address)
        transfer_comment = f"derived-1-to-2:{lib.run_id}"
        recorder.log("Starting monitor for derived wallet index 2, then sending from index 1.")
        monitor_task = asyncio.create_task(
            lib.monitor(
                wallet2_address,
                Decimal("0.030000000"),
                180,
                after_lt=before_2["last_transaction_lt"],
                expected_comment=transfer_comment,
            )
        )
        transfer_1_to_2 = await lib.payment(
            1,
            2,
            Decimal("0.030000000"),
            comment=transfer_comment,
            timeout_seconds=180,
        )
        monitor_result = await monitor_task
        after_1 = await lib.balance(wallet1_address)
        after_2 = await lib.balance(wallet2_address)

        recorder.record(
            "payment_between_derived_wallets",
            transfer_1_to_2["status"] == "confirmed"
            and is_hex_hash(transfer_1_to_2["sender_transaction_hash"])
            and after_1["balance_nano"] < before_1["balance_nano"]
            and after_2["balance_nano"] >= before_2["balance_nano"] + amount_to_nano("0.030000000") - 10_000,
            {
                "sender_transaction_hash": transfer_1_to_2["sender_transaction_hash"],
                "recipient_transaction_hash": transfer_1_to_2["recipient_transaction_hash"],
                "before_1_nano": before_1["balance_nano"],
                "after_1_nano": after_1["balance_nano"],
                "before_2_nano": before_2["balance_nano"],
                "after_2_nano": after_2["balance_nano"],
            },
        )

        recorder.record(
            "monitor_detects_incoming_payment",
            monitor_result["detected"] is True
            and is_hex_hash((monitor_result["transaction"] or {}).get("hash")),
            {
                "detected": monitor_result["detected"],
                "transaction_hash": (monitor_result["transaction"] or {}).get("hash"),
            },
        )

        history_2 = await lib.transaction_history(wallet2_address, limit=10)
        history_hashes = [tx["hash"] for tx in history_2["transactions"]]
        recorder.record(
            "transaction_history_real_transactions",
            history_2["count"] > 0 and transfer_1_to_2["recipient_transaction_hash"] in history_hashes,
            {"count": history_2["count"], "hashes": history_hashes[:5]},
        )

        recorder.log("Sweeping derived wallet index 2 back to root.")
        before_sweep_2 = await lib.balance(wallet2_address)
        sweep_2 = await lib.sweep(2, 0, timeout_seconds=180)
        after_sweep_2 = await lib.balance(wallet2_address)
        recorder.record(
            "sweep_derived_2_to_root",
            sweep_2["status"] == "confirmed"
            and is_hex_hash(sweep_2["sender_transaction_hash"])
            and after_sweep_2["balance_nano"] < before_sweep_2["balance_nano"],
            {
                "sender_transaction_hash": sweep_2["sender_transaction_hash"],
                "before_nano": before_sweep_2["balance_nano"],
                "after_nano": after_sweep_2["balance_nano"],
                "swept_nano_observed": sweep_2["swept_nano_observed"],
            },
        )

        recorder.log("Sweeping derived wallet index 1 back to root for cleanup.")
        before_sweep_1 = await lib.balance(wallet1_address)
        sweep_1 = await lib.sweep(1, 0, timeout_seconds=180)
        after_sweep_1 = await lib.balance(wallet1_address)
        recorder.record(
            "cleanup_sweep_derived_1_to_root",
            sweep_1["status"] == "confirmed"
            and is_hex_hash(sweep_1["sender_transaction_hash"])
            and after_sweep_1["balance_nano"] < before_sweep_1["balance_nano"],
            {
                "sender_transaction_hash": sweep_1["sender_transaction_hash"],
                "before_nano": before_sweep_1["balance_nano"],
                "after_nano": after_sweep_1["balance_nano"],
                "swept_nano_observed": sweep_1["swept_nano_observed"],
            },
        )

        final_root_balance = await lib.balance(wallet0_address)
        passed = all(item["passed"] for item in recorder.results)
        final_report = {
            "run_id": lib.run_id,
            "timestamp": utc_now(),
            "passed": passed,
            "network": "TON_TESTNET",
            "wallet_version": "WalletV4R2",
            "derivation": "index 0 uses the funded master wallet; index N uses WalletV4R2 with subwallet_id = 698983191 + N under the same master mnemonic",
            "tests_total": len(recorder.results),
            "tests_passed": sum(1 for item in recorder.results if item["passed"]),
            "tests_failed": sum(1 for item in recorder.results if not item["passed"]),
            "final_root_balance": final_root_balance,
            "log_file": str(recorder.log_path),
            "json_files": [
                "data/actions.json",
                "data/address_validation.json",
                "data/balances.json",
                "data/generated_seed.json",
                "data/monitoring.json",
                "data/test_results.json",
                "data/transaction_history.json",
                "data/transactions.json",
                "data/wallets.json",
                "data/final_report.json",
            ],
        }
        (DATA_DIR / "final_report.json").write_text(
            json.dumps(final_report, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        recorder.write_results()
        recorder.log(f"Finished validation run. passed={passed}")
        return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
