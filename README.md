# TON Wallet Library Usage Guide

This folder contains a working TON Testnet wallet library and a real-chain test runner.

The main source file is:

```text
ton_wallet_library.py
```

The real blockchain validation runner is:

```text
run_real_tests.py
```

The library currently uses TON Testnet through `ToncenterClient` without an API key. It has already been tested with real TON Testnet transactions.

## What This Library Does

It can:

- Generate a new TON seed phrase.
- Derive multiple Wallet V4R2 addresses under one master seed.
- Create temporary wallet addresses.
- Get wallet addresses by index.
- Get private keys by index.
- Check balances.
- Send TON payments.
- Monitor incoming payments.
- Sweep wallet funds back to another wallet.
- Read transaction history.
- Validate TON addresses.
- Store evidence in JSON files.

It is currently a wallet/payment engine, not yet a full production payment gateway.

## Current Network

The current implementation is configured for TON Testnet:

```python
NetworkGlobalID.TESTNET
```

Mainnet support would require changing the network setting and removing unsafe test logging of seeds/private keys.

## Setup

Create and activate the local virtual environment:

```powershell
& "C:\Users\SHEBIN\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m venv .venv
& ".venv\Scripts\python.exe" -m pip install -r requirements.txt
```

Run the real-chain test suite:

```powershell
& ".venv\Scripts\python.exe" run_real_tests.py
```

## Master Seed

The library currently loads the master TON seed from:

```text
phrases.py
```

It looks for:

```python
TON_SEED = "..."
```

You can also provide the seed through an environment variable:

```text
TON_MASTER_SEED
```

Environment variable takes priority over `phrases.py`.

## Wallet Derivation

The library uses Wallet V4R2 and derives multiple wallet addresses by changing the `subwallet_id`.

Index `0` is the funded master wallet:

```text
subwallet_id = 698983191
```

Index `1` uses:

```text
subwallet_id = 698983192
```

Index `2` uses:

```text
subwallet_id = 698983193
```

And so on.

This means all derived wallets are controlled by the same master seed/private key, but each index has a different TON wallet address and its own wallet state.

## Basic Usage

Use the async class for real operations:

```python
import asyncio
from ton_wallet_library import TonTestnetWalletLibrary

async def main():
    async with TonTestnetWalletLibrary() as lib:
        address = lib.get_wallet_address(0)
        balance = await lib.balance(address)
        print(address)
        print(balance)

asyncio.run(main())
```

## Functions

### `create_seed_phrase()`

Generates a new 24-word TON seed phrase and stores the result in:

```text
data/generated_seed.json
```

Example:

```python
seed_info = lib.create_seed_phrase()
```

Returns a dictionary containing:

- mnemonic
- address
- bounceable address
- public key
- private key
- network
- wallet version

Warning: this currently stores sensitive data in JSON for test evidence. Do not use this behavior on mainnet.

### `create_temp_address(index)`

Creates a deterministic temporary wallet address for a given index.

Example:

```python
wallet = lib.create_temp_address(5)
```

Returns:

- index
- subwallet ID
- non-bounceable address
- bounceable address
- public key
- private key
- derivation method

Also appends the wallet to:

```text
data/wallets.json
```

For user payment requests, you can assign one index per user or invoice.

### `get_wallet_address(index)`

Returns the non-bounceable address for a wallet index.

Example:

```python
address = lib.get_wallet_address(1)
```

For deposits into undeployed wallets, use non-bounceable addresses, usually starting with `UQ`.

### `get_private_key(index)`

Returns the private key hex for a wallet index.

Example:

```python
private_key = lib.get_private_key(1)
```

Warning: avoid exposing or logging private keys on mainnet.

### `balance(wallet_address)`

Checks real blockchain balance for an address.

Example:

```python
balance = await lib.balance("UQ...")
```

Returns:

- address
- bounceable address
- balance in nanotons
- balance in TON
- contract state
- last transaction logical time
- last transaction hash

Also appends to:

```text
data/balances.json
```

### `payment(from_wallet, to_wallet, amount)`

Sends a real TON transfer.

`from_wallet` should be a wallet index, `WalletRef`, or wallet dictionary with an index.

`to_wallet` can be another wallet index or a normal TON address.

Example:

```python
result = await lib.payment(0, 1, "0.05")
```

Example with a specific destination address:

```python
result = await lib.payment(0, "UQ_DESTINATION_ADDRESS", "0.05")
```

The amount is in TON, not nanotons.

Returns:

- from address
- to address
- amount
- comment
- external message hash
- sender transaction hash
- recipient transaction hash
- before/after balances
- confirmation status

Also appends to:

```text
data/transactions.json
```

### `monitor(wallet_address, expected_amount, timeout_seconds)`

Polls transaction history until it detects an incoming payment.

Example:

```python
result = await lib.monitor("UQ...", "0.05", 180)
```

Returns:

- detected true/false
- expected amount
- attempts
- matching transaction

Also appends to:

```text
data/monitoring.json
```

This is suitable for low-volume payment waiting. For your use case of a few payments per day, polling is fine.

### `sweep(from_wallet, to_wallet)`

Sweeps all remaining funds from one wallet into another wallet.

Example:

```python
result = await lib.sweep(1, 0)
```

This sweeps wallet index `1` back to wallet index `0`.

Example to sweep to an external address:

```python
result = await lib.sweep(1, "UQ_MAIN_WALLET_ADDRESS")
```

Returns:

- source wallet
- destination wallet
- transaction hash
- before/after balances
- observed swept amount
- status

Also appends to:

```text
data/transactions.json
```

### `transaction_history(wallet_address)`

Reads real blockchain transaction history.

Example:

```python
history = await lib.transaction_history("UQ...", limit=20)
```

Returns:

- transaction count
- transaction hashes
- logical times
- timestamps
- incoming messages
- outgoing messages
- amounts
- comments
- fees

Also appends to:

```text
data/transaction_history.json
```

### `validate_address(wallet_address)`

Checks whether a TON address is valid.

Example:

```python
valid = lib.validate_address("UQ...")
invalid = lib.validate_address("not-a-ton-address")
```

Returns:

- valid true/false
- normalized non-bounceable address if valid
- normalized bounceable address if valid
- error if invalid

Also appends to:

```text
data/address_validation.json
```

## JSON Evidence Files

The library writes runtime evidence into:

```text
data/actions.json
data/address_validation.json
data/balances.json
data/final_report.json
data/generated_seed.json
data/monitoring.json
data/test_results.json
data/transaction_history.json
data/transactions.json
data/wallets.json
```

The test runner also writes logs into:

```text
logs/
```

## Example Gateway Flow

For your project, the flow can be:

```text
1. User requests payment.
2. Create temp wallet address with create_temp_address(index).
3. Save user, index, address, expected amount, and status.
4. Show address to user.
5. Run monitor(address, expected_amount, timeout).
6. If detected and amount is enough, mark invoice paid.
7. If your condition is met, sweep funds to main wallet or send to Binance.
```

Example:

```python
async with TonTestnetWalletLibrary() as lib:
    user_wallet = lib.create_temp_address(25)
    address = user_wallet["address"]

    result = await lib.monitor(address, "1.50", 600)

    if result["detected"]:
        await lib.sweep(25, 0)
```

## Sending To Binance

Sending to Binance uses the same `payment()` function:

```python
await lib.payment(0, "BINANCE_TON_DEPOSIT_ADDRESS", "1.0")
```

But Binance TON deposits may require a memo/comment. If Binance gives you a memo, the transfer must include it as the TON comment.

Do not send TON to Binance without checking the deposit address and memo/comment in Binance first.

## Current Limitations

- Uses Toncenter HTTP, not direct LiteServer.
- Config toggle for mainnet/testnet is not added yet.
- JSON storage is not a production database.
- Seeds and private keys are currently stored for test evidence.
- No invoice database yet.
- No always-running monitor daemon yet.
- No Binance memo config yet.
- No automatic retry queue for failed sends.
- No cold/hot wallet policy yet.

## Recommended Next Production Edits

For mainnet use, change these before using real funds:

- Add `config.json` for network, provider, polling interval, main wallet, and Binance destination.
- Remove seed/private-key JSON logging.
- Move secrets out of source files.
- Use SQLite instead of only JSON for invoices and payment status.
- Add invoice IDs and statuses.
- Add idempotency using transaction hash + logical time.
- Add Binance memo/comment support.
- Add a continuous monitor service.
- Add a dry-run mode for testing actions before broadcasting.

## Safety Notes

- Testnet TON has no real value; mainnet TON does.
- Never reuse a test seed for mainnet.
- Never publish `phrases.py`, `data/generated_seed.json`, or private-key logs.
- If a Binance memo/comment is required and missing, funds may not be credited automatically.
- Polling does not cost TON. Sending, sweeping, and deploying wallet contracts does cost TON fees.
