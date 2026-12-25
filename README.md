<p align="center">
  <a href="https://ethernity.cloud" title="Ethernity Cloud">
    <img src="https://ethernity.cloud/images/dark_gradient_logo.svg" alt="Ethernity Cloud logo" width="244" />
  </a>
</p>

<h3 align="center">The Python implementation of the Ethernity CLOUD runner protocol</h3>

### Installation

To begin developing with the Ethernity Cloud Runner, you need to set up your environment:

```console
$ python -m 'venv' venv
$ source venv/bin/activate
$ pip install ethernity-cloud-runner-py
```

This command will install the necessary dependencies for the Ethernity Cloud Runner package. With the packages installed, you're ready to start utilizing the Ethernity Cloud Runner functionality and explore its capabilities for your application development.

### Environment Prerequisites

#### 1. IDE

For a streamlined development process, we recommend using Visual Studio Code—a powerful and versatile code editor that offers a seamless experience for developers. You can download Visual Studio Code from the official [website](https://code.visualstudio.com/).

After running the IDE, a new workspace will be created, where you can start developing the framework and code.

#### 2. Python

Ensure you have Python installed on your local machine. You can download Python from the official [website](https://www.python.org/downloads/).

#### 3. Wallet Setup

A wallet is a crucial tool within the Ethernity Cloud ecosystem, empowering users to securely store and transfer their data for processing. As a developer, having a Web3 dApp testing wallet is necessary.

The wallet setup process with Metamask is detailed here: [Getting started with MetaMask](https://support.metamask.io/hc/en-us/articles/360015489531-Getting-started-with-MetaMask).

This release runs on the PoX 2.0 networks of its table (`enums.ECNetwork`): the testnets of bloxberg (`("BLOXBERG", "TESTNET")`), Polygon Amoy (`("POLYGON", "AMOY")`), Ethereum Sepolia (`("ETHEREUM", "SEPOLIA")`) and LitVM LiteForge (`("LITVM", "LITEFORGE")`), each with its `-unsafe` twin, and IoTeX's testnet (`("IOTEX", "TESTNET")`). The table holds the PoX 2.0 deployment of the bloxberg testnet: the PoX `0x692De5b4AB4f782a97CCBf795903824710D4DB71` and its token tETNY `0x02882F03097fE8cD31afbdFbB5D72a498B41112c`, on chain 8995 at `https://bloxberg.ethernity.cloud`. Every other network takes a run with the contracts of a deployment given to the runner, `EthernityCloudRunner(network_name, network_type, contracts={"pox": <address>, "token": <address>})` (and `set_network(network_name, network_type, contracts=...)`); without them `connect()` raises `This release holds no PoX 2.0 contract of <network>.` and reads nothing. The networks of the PoX 1.x contracts (`("BLOXBERG", "MAINNET")`, `("POLYGON", "MAINNET")`, `("BLOXBERG", "TESTNET_POX10")`, `("POLYGON", "AMOY_POX10")`) are served by the 1.x releases: their names raise `ValueError` naming `pip install "ethernity-cloud-runner-py<2"`.

A testnet comes in two kinds. `EthernityCloudRunner("BLOXBERG", "TESTNET")` runs the securelock in an enclave the chain's ethernity-cas validator set attests, on nodes whose platform it can attest (DCAP), and the set validates the order in full, as on mainnet. `("BLOXBERG", "TESTNET_UNSAFE")` is the `-unsafe` network beside it: the same chain, for hardware SGX platforms the CAS cannot attest (EPID-only, SGX1); its enclaves are debug-signed and self-signed from their measurement, so a result proves which image ran, not that an enclave ran it, and the validators judge such an order without the challenge-derived signer check. The securelock and trustedzone of an `-unsafe` network carry `-unsafe` in their registered names (see "Choosing the trustedzone").

Before anything of a run is sent the runner checks the PoX at one block: `VERSION()` is `2.0`, `erc20Address()` is the network's token and `suitesAdmitted()` admits suite 2; it reads the image registry, the pricing, the reader, the matching and the approvals contract from the PoX (`imageRegistryAddress()` and the like). A PoX that fails the check is refused with what it answered, and nothing is sent.

### 4. Code execution

To execute a new task using the Ethernity Cloud Runner, follow the template provided below. Insert your code into the designated section; the runner delivers the task's artefacts, submits the task on chain and verifies the result.

```python
# ethernity_task.py
import os
import time

from dotenv import load_dotenv

from ethernity_cloud_runner_py.runner import EthernityCloudRunner  # type: ignore


def execute_task() -> None:
    load_dotenv()
    code = '___etny_result___("Hello, Python World!")'

    runner = EthernityCloudRunner("BLOXBERG", "TESTNET")
    runner.set_private_key(os.environ["PRIVATE_KEY"])
    # The task's files are added to a Kubo RPC API of your own; the token is
    # its writer token, where it takes one.
    runner.set_storage_ipfs(os.environ["IPFS_API"], os.environ.get("IPFS_TOKEN", ""))
    runner.connect()

    # Without max_price_per_cu_hour_wei the runner bids the price of the
    # network's quote() and its headroom (see "Task resources").
    resources = {
        "cpu": 1,
        "memory": 1,
        "storage": 40,
        "bandwidth": 1,
    }
    # run(resources, securelock, version, code): the securelock is the name
    # ecld-publish registered your dApp's enclave under, and "v3" the protocol
    # version the image registry lists it under. run() returns at once and the
    # task proceeds on a thread of its own.
    runner.run(resources, "my-dapp-securelock", "v3", code)

    while runner.is_running():
        time.sleep(1)
    state = runner.get_state()
    if state["status"] == "SUCCESS":
        print(runner.get_result()["value"])
    else:
        print(f"Error: {state['last_error']}")


if __name__ == "__main__":
    execute_task()

```

Save the above script as `ethernity_task.py` and run it from the command line:

```sh
$ python ethernity_task.py
```

make sure to have .env file with the following content (the key is 64 hex digits, prefixed with `0x`; the API is the Kubo RPC API the task's files are added to):

```sh
PRIVATE_KEY=0x42....
IPFS_API=http://127.0.0.1:5001/api/v0
```
Without the key the script will not be able to make blockchain transactions.

This script connects the runner with the wallet's key, submits the task and polls its state until it finishes; the result or the error is printed to the console.

### Choosing the trustedzone

`run()` and `run_session()` take `trustedzone_enclave`, the trustedzone the securelock was built against. It defaults to the network's (`etny-pynithy-testnet-pox20` on the bloxberg testnet, a trustedzone the chain's ethernity-cas validator set provisions); a nodenithy dApp passes `etny-nodenithy-testnet-pox20`.

A securelock published without a CAS (`<project>-unsafe`) runs on an `-unsafe` network, which you choose by name: `EthernityCloudRunner("BLOXBERG", "TESTNET_UNSAFE")` or `EthernityCloudRunner("LITVM", "LITEFORGE_UNSAFE")`. An `-unsafe` network has the chain of the network it is named after; its trustedzone is the default trustedzone of that network with `-unsafe` after it (`etny-pynithy-testnet-pox20-unsafe`, `ecld-pynithy-litvm-testnet-pox20-unsafe` on LitVM), and a nodenithy dApp passes the `etny-nodenithy-...-pox20-unsafe` one. The runner runs an `-unsafe` trustedzone only on an `-unsafe` network and runs nothing else there, so a task that runs without a CAS always says so in the network it names.

### The images' suite-2 key sets

An image's suite-2 (post-quantum) key stands in the Image Registry beside its certificate, as its key set. Before it seals anything, a run and a session read the key set of the securelock image (`imageKeySet(hash, 2)`) and of the trustedzone image (`trustedZoneImageKeySet(hash, 2)`), each image's session name, and the validators' record of each key set's SHA-256 in their key store, which the network's PoX names (`approvalsAddress()`, its `registry()`, that registry's `keyStore()`, `identityKey("<session>/keyset/2")`). Each key set is held to its form (1,677 bytes: `ECKS`, form 1, suite 2, a key version of at least 1, kem_id 0x0051, the MLKEM1024-P384 key with a valid P-384 point and ML-KEM-1024 key), its session name (1 to 247 bytes without `/`) and the record (the key version and the digest). On an `-unsafe` network the key sets are held to their form alone: no session or record stands behind them. An image whose key set is absent or fails a check gets no request: the run ends before any transaction, its `last_error` naming each image and the check it failed. A dApp published without the key sets of its images is published again with an SDK of this release.

### Post-quantum requests and the result key

Every request of this release is of suite 2. For each request the runner draws a client challenge (32 bytes from the operating system's CSPRNG) and a result key pair of its own (MLKEM768-X25519, from a 32-byte seed); nothing of either is derived from the wallet. It seals the blob `challenge=<64 hex>;resultkey=647a:<base64 of the 1,216-byte public key>` to the trustedzone's key set (HPKE: MLKEM1024-P384, HKDF-SHA384, AES-256-GCM; the envelope `ECE2`) and stores it as one line of standard base64 whose CID, a CIDv1 of one raw block, is field 4 of the request's image string; field 5 of that string is empty. The code and the input are sealed to the same key in chunks, bound to the wallet that sends the request, the network's chain and PoX and the digest of the challenge's CID, so they open in no request of another wallet, chain, PoX or challenge. The payload string is `v4:<cid>:<sha256>`, the input string `v4:<cid>:<sha256>` (`v4::<sha256 of nothing>` without an input) and `v4s::<sha256 of nothing>` for a session; `list_sessions()` tells a session by the input string's prefix, and `attach_session()` by the session flag of the request's images (`getDORequestImages`).

The trustedzone seals the order's result to the result key (the envelope `ECR2`, stored as `result.txt` in lower-case hex). The runner opens it with the request's keys after the result's signer passes, and checks its SHA-256 against the result string; a result that does not open is reported in the log and gives no result, and the request is not sent again. A result of task code 32 (`CONFIG_ERROR`, which ends among others an order whose challenge holds no result key) is given with its code and no value, and no `result.txt` is read for it.

The keys of each request (its client challenge and its result key's seed) are kept before the request is sent, as one file a request, `<challenge CID>.key`, in `~/.ethernity-cloud/keys` (or `ETHERNITY_CLOUD_KEY_DIR`), readable by its owner alone, the file and then its directory entry flushed to the disk; no request is sent when they cannot be kept, or when they do not come back from the file as they were written. Each file is sealed under a key made from the wallet's signature of a fixed text ("Ethernity Cloud result keys, version 1", which sends no transaction and costs no gas): the runner asks the wallet for it twice before it writes or reads the first file and holds it in memory alone. A wallet that signs the text differently each time it is asked could not open its files again, so the run ends with that reason and sends no request; `runner.set_key_store(FileKeyStore(seal="none"))` keeps the files not sealed, and only that setting does. A copy of the directory opens the results of its requests on another machine, for the same wallet, and `attach_session()` finds a session's keys there by its challenge's CID. `runner.export_result_key(challenge_cid)` gives the keys of one request as a file's text not sealed, for a copy kept elsewhere; either runner's store reads it. A result whose keys are lost does not open for anyone. `runner.set_key_store(store)` keeps the files in another store (`result_keys.ResultKeyStore`: `seal`, `put`, `get`, `delete`, `names` and `location`).

### The escrow and a wallet below it

A request's escrow is read at one block before the request: the bid times the GFLOPS ceiling times the hours, over 100, floored once; the network's, the validators' and the publishers' fees of it, each floored by itself; and the chain fee of the request's relays (`chainFeeOf`). The PoX takes it from the wallet's balance inside the PoX first (where the escrow of a cancelled request and of a rejected order goes) and pulls the rest from the token. Where the token's allowance of the PoX is below that rest, the runner approves the PoX for the whole escrow (`Approving the PoX <pox> for the escrow of <escrow> wei of <token>`), and the approval stands once the allowance is at or above the escrow. An allowance at or above the rest is left as it stands, and nothing is approved where the balance inside the PoX pays the whole escrow. An add the PoX refuses at its estimate, or that is mined reverted, took nothing: the escrow and the funds are read again and, where one of them moved, the cover and the add are made again, three times at most. `escrow_wei` in `resources` is the most a request takes: a higher escrow is refused before anything is sent. `runner.quote_task(resources, securelock)` gives the price per CU-hour, the bid, the lowest bid at which a listed node matches, the escrow and its parts, reading and sending nothing else.

A wallet whose token balance does not cover what the balance inside the PoX leaves draws its token's `faucet()` before the request: tETNY on the bloxberg testnet, tECLD on Polygon Amoy while the wallet holds less than 100 tECLD, the balance below which that faucet gives. A wallet the faucet leaves short is refused before the request, with the escrow, both balances and the amount a transfer has to bring.

### Changing the network

`runner.set_network(name, type)` moves a runner to another network of the table, before or after `connect()`. On a connected runner it builds the protocol and token contracts again for the network set, as `connect()` builds them, so every later read and transaction goes to that network's contracts at its RPC, signed for its chain; the image registry is read from the network set at the next run. The key, a storage set with `set_storage_ipfs`, the resources and the last run's result stay; the order with its request's challenge and block, the node and the enclave details of the network left are dropped, and an intake storage is rebuilt under the new network's key. The protocol contract of the network left sends nothing more: a transaction asked of it raises `errors.RunEndedError`.

- A ceiling set with `set_max_fee_per_gas` stays with the runner: it is the ceiling on the network set, ahead of that network's default.
- A call that names the network the runner is on does all of the above as well: on a connected runner the contracts are built again, and the order, the node and the enclave details are dropped.
- The ESR state cache keeps each network's states under its chain id and the state registry its PoX names: `esr_read` serves a state only on the chain and of the registry it was cached for. In a cache file (`enable_state_cache(file=...)`) the key of an entry is `<chain id>|<state registry>|<enclave wallet>|<state key>`, the chain id in decimal digits and the registry and the wallet in lower case (`80002|0xa2...|0x5e...|counter`), and an entry is `{"state", "version", "cid", "wallet", "chainId", "registry", "savedAt"}`, as the JavaScript runner's cache file holds it; LOCAL mode keeps its states under `LOCAL||<enclave wallet>|<state key>`. Entries under any other key, one a release before wrote under the network's name among them, are not read.
- `esr_read` reads the network once, as it begins: its cache key, its free check and its state-fetch task are those of that network. When the runner was moved before the task would be run, `esr_read` raises `RuntimeError` and runs none.

A call that raises leaves the runner on its network, unchanged:

- `ValueError` for a name or a type the table does not hold;
- `RuntimeError` while something of the runner is in progress: a run whose thread is at work, after which the call is taken; a `connect()`, a `run_session()` or an `attach_session()` under way in another thread; or a session handle the runner returned, which keeps the runner in progress until its `session.close(wait=True)` has returned the session's summary or the runner is closed with `runner.close()`, whatever became of a later `run_session()` or `attach_session()` of the same runner. After `close()` the runner takes the key and `connect()` again. Another `EthernityCloudRunner` serves the other network meanwhile;
- `RuntimeError` after `close()` while the thread of the run it ended is still at work, and when `close()` was called while the call waited (see "Closing the runner");
- `ConnectionError` when the provider of the network set does not answer a connected runner.

### Changing the wallet

`runner.set_private_key(key)` gives a runner another wallet, before or after `connect()`; the key is 64 hex digits prefixed with `0x`. On a connected runner it builds the protocol contract again for the runner's network with the new signer, as `connect()` builds it, so every later transaction is signed by the new wallet and every read (its balance, its allowance, its orders) is made for it. The network, the storage, the ceiling set with `set_max_fee_per_gas`, the resources, the ESR state cache and the last run's result stay; the order the previous wallet had in hand, with its request's challenge and block and its node, is dropped. The protocol contract built with the previous signer sends nothing more: a transaction asked of it raises `errors.RunEndedError`.

A call that raises leaves the runner with its wallet, unchanged, and no message of the call holds the key:

- `ValueError` for a string of another form (`Invalid private key format. Must be 64 hex chars prefixed with 0x.`), for the key zero (`Invalid private key: it is zero, and a secp256k1 private key is from 1 to the order of the curve less 1.`), and the error `eth_account` raises for a key it does not take;
- `RuntimeError` while something of the runner is in progress, after `close()` while the thread of the run it ended is still at work, and when `close()` was called while the call waited, as `set_network` raises them: another `EthernityCloudRunner` serves the other wallet meanwhile.

### One runner, several threads

`connect()`, `run()`, `run_session()` and `attach_session()` work under one lock of the runner: `connect()` and `run()` hold it while they build the contract or start the run's thread, `run_session()` and `attach_session()` for the whole call. A call made while another holds the lock waits for it. `set_network()` and `set_private_key()` take the same lock without waiting, so a change of the network or the wallet made from another thread is done before such a call starts or is refused during it, and a submission is sent to one network with one wallet.

An order id names an order of one network and one wallet, those the runner has when `attach_session()` is called. An `attach_session()` that waited for a `set_network()` or a `set_private_key()` reads nothing and raises `RuntimeError`; one that waited while `close()` was called raises the error of a closed runner below; one that waited for anything else attaches once that is done:

```
attach_session() waited for a change of this runner, which is on POLYGON AMOY_POX10 with the wallet 0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A; order 7 was asked for on POLYGON AMOY with the wallet 0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A, and an order id names an order of one network and one wallet. Call attach_session() again for the order meant.
```

`run()`, `run_session()` and `attach_session()` raise `RuntimeError("A task is already running.")` while a run of the runner is in progress, and a refused call changes nothing of that run; `run()` raises it while a session handle of the runner is open as well. One runner serves one run at a time: use one `EthernityCloudRunner` per task for tasks in parallel.

`close()` is serialised with `connect()`, `set_network()` and `set_private_key()`. One of them that is building and assigning the runner's contract, network or key when `close()` is called is waited for (one RPC request at most, see "RPC requests"), and `close()` then ends what it assigned. One that began before `close()` was done and waited for it does nothing and raises `RuntimeError`; so do `connect()`, `run()`, `run_session()` and `attach_session()` when they waited for the runner's lock while `close()` was called:

```
The runner was closed with close() while set_network() waited for it: set_network() did nothing. A closed runner takes a key with set_private_key() and connect() again; another EthernityCloudRunner serves meanwhile.
```

### Session handles

The handle `run_session()` or `attach_session()` returns works through what the runner held when the handle was made, whatever the runner holds later: its input rows and its close row go through that protocol contract (its network, its PoX and its signer, which alone holds the wallet key), and its reads are made on it. Its inputs are sealed, as session inputs of its order, to the suite-2 key set of the trustedzone build the session's start verifies under: the key set the request was sealed to where that is the build, else the one the key-set gate reads for the request's securelock image (field 2 of its image string) and that build. Its rows and their objects open with the keys of its request. An input's bytes go through the storage the runner has when the input is sent, so `set_storage_ipfs` during a session serves the inputs after it.

A handle keeps its runner in progress until its `session.close(wait=True)` has returned the session's summary, or until `runner.close()`: `set_network()`, `set_private_key()` and `run()` are refused meanwhile, and a `run_session()` or an `attach_session()` of the same runner that fails does not end that. Once `session.close(wait=True)` has returned, the handle is out of the runner's handles and the runner takes those calls again while it holds no other handle; a later `close(wait=True)` of the handle returns the same summary and reads nothing. After `session.close(wait=False)` the runner keeps the handle, and `set_network()` and `set_private_key()` stay refused, since a `close(wait=True)` made later reads the summary through the runner. `runner.close()` detaches every handle the runner holds (see "Closing the runner").

`session.close(wait=True)` and `session.terminate(wait=True)` read the summary of the handle's own order as a task's result is read (`get_result_from_order`), with the keys of the handle's request: those `run_session()` holds in memory, or, for the handle of `attach_session()`, those the key store gives under the CID of the request's challenge; `attach_session()` and `attach_task()` of an order whose keys the key store does not hold raise `RequestError` and make no handle, the sentence naming what serves the order: `Attach where they are, or cancel_request(<id>).` for a request no order runs on yet, `Attach where they are, or terminate_order(<order>).` for an order that runs, and `Attach where they are.` for one that has ended. `attach_session(order_id)` approves an order that waits for its approval; `attach_session(order_id, approve=False)` approves and rejects nothing, tells `Order <o> waits for its approval and was not approved: its handle sends nothing until the order is approved, which attach_session(<o>) does.`, and gives a handle whose `send_input()` and `close()` raise `SessionError` (`Order <o> waits for its approval: nothing was sent. attach_session(<o>) approves it.`) until the order is approved, and serve as any handle's after that. The summary is the result's dict with `unanswered`, the handles of the input rows no output row answers, `session_started` (see "Closing a session") and `fold_matches`: `None` where the result's `outputs_counted` is `None`, else whether the handle holds that many output rows and the start head folded over them is the result's field 9. A session whose start fails its test gives no summary (`None`). The summary's `input_transaction_hash`, `image_hash`, `script_hash` and `file_set_hash` are those of the session's request for the handle of `run_session()`, whatever task the runner has sent since, and `None` for the handle of `attach_session()`. `runner.attach_task(order_id)`, or `attach_task(request_id=...)`, goes on with a task from where its request stands with the keys the key store gives, checks the PoX as a run does once the keys are found, and approves nothing where it holds none, the PoX is refused or a file of the request is served by no endpoint. `poll_outputs()` reads the rows in one thread at a time, so `on_output()` and `wait_output()`, `wait_outputs()` or `close()` in another thread take each message once.

### Closing the runner

`runner.close()` stops the runner, drops its key, its contracts and its storage, and ends what is in progress:

- A run in progress ends. Its thread sends no transaction after `close()` returns: a transaction it is handing to the node when `close()` is called is handed over first, `close()` waiting for that one request, and a send it reaches later raises `errors.RunEndedError` inside the thread and is not made; nothing is tried again, and the runner's status and error stay as `close()` set them. `close()` waits two block times for the thread; the status it leaves is `ERROR` where the thread is still at work then, else `SUCCESS`, and `last_error` stays as it is. A thread still at work after that (in a request to the RPC or the storage, or in a wait between two) is waited for again by the next `connect()`, `run()`, `run_session()`, `attach_session()`, `set_network()` or `set_private_key()`, for up to `RUN_END_WAIT_SECONDS` (30 s, a constant of `ethernity_cloud_runner_py.runner`); the call is taken once the thread has ended and raises `RuntimeError` otherwise:

```
The run this runner was closed during is still at work in its thread, which was waited for 30 s: connect() is refused until that thread has ended. The thread sends no transaction. Call again later, or use another EthernityCloudRunner.
```

  The thread can be in a wait longer than 30 s when the runner is closed, and the next call then raises this error after 30 s while the thread sends nothing: `retry_operation` waits up to 60 s between two tries, a resubmission after an operator fault waits `retry_delay` (30 s by default), an add to the storage waits up to 600 s for the API to take a chunk, and a read of the storage takes up to 70 s per endpoint.
- A `run_session()` or an `attach_session()` under way in another thread sends nothing more, returns no handle and raises `errors.RunEndedError`; where the call was in a read or a wait when the runner was closed, the error of that step is the cause of the `RunEndedError`. When a `run_session()` had sent its DO request, which holds the request's escrow once mined, the error names it (also a request whose transaction was handed to the node before `close()`, which the node may mine), its `request_id` (once known) and `request_hash` attributes carry it, and its message says how the escrow comes back: on a connected runner of the same network and wallet, `runner.cancel_request(request_id)` returns it while no order of the request runs; once a node has placed an order on it, `list_requests()` names the request with its order and the order's status, `attach_session(order_id)` approves the order and gives a handle that closes it, and `list_sessions()` names the order once it is approved and runs.
- Every session handle the runner returned is detached. Its `send_input()`, `read()`, `poll_outputs()`, `wait_output()`, `wait_outputs()`, `handles()`, `get_status()`, `remaining_seconds()`, `close()` and `terminate()` raise `SessionError` and send nothing, one of them waiting in another thread ends with that error, and its `is_running()` answers `False` (a handle holds no wallet key at any time):

```
The runner was closed with close(): this handle of a session on POLYGON AMOY sends and reads nothing more. The session's order stays as it is on chain; attach_session(order_id) on a connected runner of that network and wallet gives a new handle.
```

- No protocol contract the runner built sends anything more: a transaction asked of it raises `errors.RunEndedError`. That is the contract the runner held, the one a run began with and the one a handle was made with, which are other objects than the runner's when `connect()` was called again since, and any other the runner built that is still referenced.
- A `connect()`, `set_network()` or `set_private_key()` of another thread is waited for and its outcome ended, or it raises (see "One runner, several threads").
- A closed runner holds no protocol contract: `run()`, `run_session()` and `attach_session()` raise `RuntimeError` before they write or send anything, as they do on a runner never connected, until a key is set and `connect()` is called again:

```
run() needs a connected runner: this one holds no protocol contract (it was not connected, or it was closed with close()). Give it a key with set_private_key() and call connect() first.
```

### RPC requests

Each call to a network's RPC is one HTTP request, which web3 does not send again (`rpc.rpc_provider`): its timeout is 5 s for the connection, which a slow TLS handshake passes, and 10 s for the answer (`rpc.RPC_TIMEOUT`), and in the thread that built the contract a connection that cannot be made is tried once more, at once. One request takes 20 s at its longest (`rpc.RPC_REQUEST_MAX_SECONDS`: two connections that each take their 5 s and an answer that does not come in 10 s), 15 s in another thread; an RPC that accepts the connection and never answers takes 10 s. web3 asks the chain id (`eth_chainId`) before every call, gas estimate and transaction it validates; a provider asks it once in each thread and keeps the answer, since an RPC's chain does not change, and asks every other request each time.

What is asked again is asked by the runner, between two requests, and not again in the thread of a run `close()` ended:

- a run's transaction (the faucet draw, the token's approval, the request, the approval or the rejection of an order, the cancel of a request, a session's input and close rows; `sends.Sender`) serves one purpose, whose standing is read from the chain at one block: its gas is estimated at the head, read before it; an estimate that reverts is a refusal only where the call reverts at that block too, a node's error answer to the estimate is told and raised with nothing sent (see below), and an estimate no node answered, or answered for a block the replica does not hold, is made again 5 s later; the head, the latest block whose base fee its fee is computed at (on a network with EIP-1559 fees) and the wallet's pending count are read again every 5 s while their read fails, whatever the failure; its nonce is chosen under a lock of the process, past every nonce a send of the process holds open for the wallet, so two runners of one wallet take two nonces; its signed bytes are handed to the node again, the same bytes, while the hand-over is not answered, and a hand-over no node received (every try refused untaken) refuses the send with nothing sent. A receipt of any of its hashes decides it (status 0: the reason, read by replaying the call at its block); without one, the wallet's count at the block the send is judged at decides whether it is pending, handed over again every 30 s, or past its nonce, where the purpose's effect decides: the purpose stands (a transaction the wallet sped up), or it is lost and only then sent again as a new transaction. A replica that does not hold the block, or answers a log query empty, decides nothing. While the chain makes no block for 180 s the run says so, and after 60 s without a receipt it says the transaction is waited for and not sent a second time; on a network with EIP-1559 fees a base fee above the open transaction's fee signs it again at the same nonce, at a fee at least 12.5 % above the last, within the ceiling. The wait has no end of its own: it ends with the run;
- the reads before a request (the PoX's check, the terms, the escrow and the funds) are tried three times, two seconds apart, and the run ends with the last error, nothing sent; a read at one block that a replica does not hold is made again at the same block five times, two seconds apart; `esr_version()` and `esr_nonce()` are asked up to three times, two seconds apart, while the RPC does not serve them (`rpc.read_again`); a read the contract refuses (a revert) is raised at once; `attach_session()`'s reads of the order, its request and its status, at one block, are made again every 5 s (`CHAIN_POLL_SECONDS`) while the RPC does not serve them, until `close()` ends the call;
- the question whether the RPC answers (`connect()`, `set_network()`, the check at the start of a run or a session) is asked up to three times, two seconds apart, while the RPC refuses it (an HTTP error status, a connection refused or reset) and not again after a question that timed out (`rpc.rpc_answers`): `connect()` or `set_network()` on an RPC that does not answer takes one request, 20 s at its longest;
- the wait for a node's order and the result polls read again at their next poll; a session handle's read that the RPC does not serve keeps what the handle holds and is made again at its next read, every 5 s of a wait, and a wait of the handle ends with the runner's `close()`; the ESR version wait reads the state once a round and, where that read fails, reads again at its next interval. A failed read of a wait is told at DEBUG (a node's error answer at INFO); where the reads of one wait, or a session handle's reads across its waits, have failed for 60 s of the runner's clock with none answering between, the runner tells once at WARNING `The reads of the wait have failed for 60 s with none answering (<message>); they are made again.` (`the wait` is `session <order>` for a handle), and once more when a read answers again, `The reads of the wait answer again after <s> s of failed reads.`

A read of an id the caller passes (`cancel_request`, `attach_task`, `attach_session`, `terminate_order`, `settlement`, `reclaim`) that the contract reverts with its reason ends the call at once, nothing sent, with `chain_reads.ReadReverted` (`The contract reverts the read at block <B>: The order id does not exist. Nothing was sent.`), where its block is not below a head the call already read; a revert at a block below such a head is a replica behind, and the read is made again at the next poll, as every other revert of a wait is.

web3 writes a record of its own, `An RPC error was returned by the node. ...`, for each error a node answers; the runner's constructor installs a filter (`errors.install_web3_rpc_error_filter`) under which that record is of level DEBUG and reaches no log that is not open to DEBUG. A node's error answer is told from a revert by the node's own message and data, as web3 carries them, whatever class web3 raises the answer as (`chain_reads.node_answer`): an answer whose message or data names a revert, or whose data is revert data (`0x` and four bytes or more of hex digits), is the contract's; every other, but the answer of a replica that does not hold the block, is a node's error (`chain_reads.NodeError`). The runner tells such an error in a line of its own that names the read or the send that met it, the node's message and what follows: `The read of orderOfDORequest(7) met the node's error (<message>); it is made again in 5 s.` for a read of a wait, `<send>: the node answered its gas estimate with an error (<message>); nothing was sent.` for an estimate, whose error the call then raises, and `<send>: the node refused the transaction (<message>); nothing was sent.` for a first hand-over the node refuses (`sends.SendRefused`).

### Closing a session

`session.close(wait=True)` writes the session's close row once the handle's sends before it have ended and a read holds every row of the session. Nothing is sent to a session that takes no input any more (its status 2 or 3); where the rows bought leave no place for the close row among the inputs, the order is terminated instead; with an hour or more of the order left, the runner says that the order is paid for its hours and that `terminate()` ends it at the hours served. With `wait` true it then waits until the order has ended and a read holds every row of its session, and returns the session summary. The answers to the session's inputs are output rows and arrive before the close; the order ends after the trustedzone has found those rows on chain and the node has sent the result, which takes at least one more block. An application that does not read the summary calls `session.close(wait=False)`, which returns once the close row has landed. `session.terminate(wait=True)` terminates the order instead, saying first what a termination pays and, where an input no output answers is on its way within its limit, how many seconds it has been on its way: the seconds from the later of its input row's block time and the session's start time plus the run's allowance (`allowanceSeconds` of the parameter set in force at the order's approval, else the network's), 0 before that time, which stands for the run's block the validators count from and which no call reads before the result. A summary says in `session_started` whether the session started; `terminate(wait=True)` of a session that never started returns once the order has ended (past its start deadline the runner expires it), with `session_started` `False`, `unanswered` the empty list and `fold_matches` `None`.

The runner accepts a result only when the transaction the enclave signed is `_addResultToOrder` for this order, addressed to this network's protocol contract and signed for this chain, and its signer is the wallet derived from the task's challenge.

### `___etny_result___` function

The `___etny_result___` function is a special function used in Ethernity Cloud Runner tasks. When executing a task, this function allows the task code to send the result back from the Ethernity Cloud platform.

In the context of the Ethernity Cloud Runner, tasks are executed in a decentralized and distributed manner. The `___etny_result___` function acts as a communication channel between the task code and the Ethernity Cloud platform. When the function is called with the result data as its argument, it sends the result back to the platform, where it can be processed and stored.

This special function plays a crucial role in ensuring that the results of executed tasks are properly recorded and accessible. It enables seamless interaction with the Ethernity Cloud platform, making it a key component of the Ethernity Cloud Runner's functionality.


### Following progress

`run()` returns as soon as the task is handed to a thread of its own; the runner is polled for its state:

- A run begins, once `run()`'s refusals have passed, from the status `RUNNING` and the progress `INIT`, as a first run does, with no `last_error`, no result and no event of the run before in `processed_events` or `remaining_events`; a refused call changes nothing of the state. `run_session()` and `attach_task()` begin the same way and keep no result as the runner's: after either `get_result()` answers `None`, and the handle or the call's answer holds the result. One of them that raises once it has begun leaves the status `ERROR` with the error's text as `last_error`.
- `is_running()` is `True` while that thread works and `False` once the task has finished or failed.
- `get_state()` returns a dict: `status` is the `ECStatus` name, `RUNNING` until the task ends in `SUCCESS` or `ERROR`; `progress` is the `ECEvent` name of the step the task is at, set after the status and the last error at an end, so the progress `FINISHED` comes with the end's status; `last_error` is the message of the failure that set `ERROR`, `None` otherwise; `result` is what `get_result()` returns; `processed_events` lists the `ECEvent` names already completed and `remaining_events` those still queued.
- `get_result()` returns `None` until the task has finished, then a dict whose `value` is what the task passed to `___etny_result___`, `result_task_code` the name of the enclave's task code (`SUCCESS`, `PAYLOAD_CHECKSUM_ERROR`, ...), `result_task_code_int` its number, `success` whether that code is `0`, and `order_id` the order the result was read from.

A task the enclave reports with a non-zero task code, such as `BASE_EXCEPTION` for an exception raised in the dApp, ends in `ERROR`: `last_error` names the code, and `get_result()` still returns the result, whose `value` is the enclave's error report (for an exception, its traceback). A task whose order its data owner terminated (`TERMINATED`, task code 43) ends in `ERROR` with `Order <n> was terminated by its data owner: the hours it served are billed, at least one once it started; at block <B> the reader's settlementOf answers hoursBilled <h>. settlement(<n>) reads what the validators' verdict decides.`, the hours left out where the reader's `settlementOf` does not answer.

### Input dataset

`run(..., input_data="...")` sends a string to the task as its input dataset, read in the payload as `___etny_data_set___` (`ecld.input`). It is sealed to the trustedzone's suite-2 key and stored like the payload, and the request carries its sha256, which the trustedzone verifies before the securelock receives it. An interactive session takes its inputs through `send_input` instead.

Every artefact (challenge, payload, input) is stored as an IPFS node with its default settings stores a file added with `--cid-version=1 --raw-leaves`: in blocks of 256 KiB, a single block as it is, several under a UnixFS tree. The runner computes that CID itself and adds each artefact to the IPFS API of the application's own before the request names it: an API that answers another CID for the bytes refuses the run, with nothing sent. A sealed code or input above the bound of a file of the PoX's parameter set (the smaller of the one in force and one that waits; 104,857,600 bytes where the PoX names no matching) is refused unless `resources` gives `allow_large_files`, as its checksum is not checked against the file the operator delivers.

The `ECEvent` steps, in order: `INIT` (the PoX's release, the images and their key sets, and the request's terms are read; the artefacts are added to the storage, the escrow is covered and the DO request is added), `CREATED` (waits for a node to place an order), `ORDER_PLACED` (the order is approved), `IN_PROGRESS` (the result is awaited and verified) and `FINISHED`. A run that fails after its request was added and before its order was approved ends with a `last_error` that names the request and how its escrow comes back. A failure on the operator's side (an order that times out, a result that does not verify, an operator-fault task code) resubmits the task as a new DO request up to `max_retries` times (an argument of `run()`, 2 by default) before `ERROR` is set.

### Task resources

```python
resources = {
    "cpu": 1,
    "memory": 1,
    "storage": 40,
    "bandwidth": 1,
    "max_price_per_cu_hour_wei": 10 ** 18,
    "execution": {"durationHours": 1, "maxGflops": 100},
}
```

The `resources` parameter, the first argument of `run()` and `run_session()`, holds the settings of the request; a key it holds that the release does not read is refused by its name before anything is sent, and so is a setting that is no whole number of 0 or more. Each setting given stands before the execution object's value of it.

- `cpu`, `memory`, `storage`, `bandwidth`: the node's resources the request asks for (1, 1, 40 and 1 where none is given).
- `execution`: the execution object of the PoX's execution schema (`durationHours`, `maxGflops`, `headroomPercent`, `parallelism`, `session` and `esr`), held to its schema; `duration` is its `durationHours`.
- `max_price_per_cu_hour_wei`: the bid, in wei per CU-hour. Without it the runner bids the price of the network's `quote()` and `headroomPercent` of it (25 % by default), rounded down, and says so.
- `max_gflops`, `required_gflops`: the GFLOPS ceiling the escrow is counted at (the pricing's default where 0) and the least a node must offer.
- `relays_per_hour`, `gas_level`, `commits`, `new_keys`: the chain fee's terms; without `relays_per_hour` it follows from the execution object.
- `epc_mib`: the least EPC the node gives the enclave, above the image's own.
- `escrow_wei`: the most the request's escrow is.
- `allow_marked_image`, `allow_large_files`: take an image the PoX's matching marks, and a sealed file above the bound of a file.
- `taskPrice` and `validators`, the keys of the releases before, are passed over, which is told.

Before the request the runner reads, at one block: the pricing's bounds (the hours and the GFLOPS, refused outside them), the securelock image's records and EPC units in the registry (told), the matching's mark of the image, a pinned node's record, offer, bond and standing (each refused by name), and the wallet's requests of the last two hours that are still open, each told with its escrow. A run whose settings declare no commits (`commits` 0, the execution object's `esr.expectedCommits` 0 by default) is told at WARNING before its add: `This run declares no commits (execution.esr.expectedCommits 0): a dApp that commits state ends under code 34.` A network whose matching serves requests by claims is refused, since this release does not read claims.

When no node places an order on the request within the order wait (`runner.set_order_wait(seconds)`, default 1800 s of chain time from the request's creation), the runner cancels the request at a block at least 60 s of chain time after the first block it read past the wait, and its escrow goes to the wallet's balance inside the PoX; the run ends with `Request <id> was cancelled; its escrow is in your balance inside the PoX.` If a node booked the request before the cancel, the run goes on with that node's order.

Each minute of the wait is told: `Request <id>: no node has placed an order on it for <m> min.` When the wait begins and at every tenth line after, the runner asks the PoX's reader (`cheapestOffer`), at one block, over the newest 1,024 offers (DP requests) at the most, 256 a call, for the cheapest AVAILABLE offer that covers the request's resources within its GFLOPS ceiling, the GFLOPS it holds the offer to being those a node is held to: the request's `required_gflops`, and where it gives none its ceiling where that is 1 to 99, else 100. Where none does, the line adds `No AVAILABLE offer at block <B> covers it within its ceiling of <c> GFLOPS; the cheapest AVAILABLE offer that covers its resources holds <g> GFLOPS.`, or, where no offer covers the resources under any ceiling either, `No AVAILABLE offer at block <B> covers its resources.`; with more than 1,024 offers `at block <B>` reads `among the newest 1,024 offers at block <B>`. Where an offer covers the request the line is the wait's alone. The reader sees an offer's resources, its GFLOPS, its tip and whether it is AVAILABLE, and nothing of the node's templates, its record, whether it lives, its price against the bid or whom a request is pinned to: an offer it answers can belong to a node that takes no order. A read that fails changes nothing of the wait and is told at DEBUG. An order is approved only while its end (its placement plus the request's hours) lies its start time-out and 600 s ahead; otherwise it is rejected, which leaves the request open with its whole escrow, and the wait for a node goes on, as after a rejection by the node. A pinned request's order is born approved. Before a cancel, a rejection or an approval the request is held to the run's challenge: where a reorganization of the chain gave its id to another request, the run's request is looked for again among the requests added after the count read before its add.

`runner.list_requests(hours=None)` lists the wallet's requests of the last `hours` of chain time (by default the longest order, `params().maxOrderHours`, and a day), read at one block and nothing sent, each as a dict: `do_request_id`, `status` (0 available, 1 booked, 2 cancelled), `escrow_wei`, `order_id` (the order placed on it, also one a rejection ended; `None` without one), `order_status`, `outcome`, `session` and `keys_held` (whether the key store holds the keys its result opens with). The wallet's requests are found from its `_addDORequestEV` logs up to the network's reading depth below that block, and above it by calls: a replica that answers a log query empty leaves out the requests below that depth.

`runner.cancel_request(request_id)` cancels a request of the wallet, whose escrow goes to the wallet's balance inside the PoX: an available one, or one an open order books, whose order is rejected first (again where a node books it in between, three times at most); one whose order runs is refused, as `runner.terminate_order(order_id)` ends it, and so is one whose order has ended. It sends nothing where the request's state refuses.

### The fee ceiling

On a network with EIP-1559 fees (Polygon mainnet and Polygon Amoy, the IoTeX Testnet, Ethereum Sepolia, LitVM LiteForge) every transaction the runner sends (a testnet faucet draw, the token approval, the DO request, the approval or the rejection of an order, the cancel of a request, a session's input and close rows) offers a `maxFeePerGas` of the latest block's base fee plus 10 %, plus the network's priority fee, and is sent only when that fee is within a ceiling. The ceiling is, in this order:

- the value given to `runner.set_max_fee_per_gas(gwei)`, which is called before or after `connect()`;
- the environment variable `ECLD_MAX_FEE_PER_GAS`, when it is set and not empty; it is read at each send;
- the network's default, the `MAX_FEE_PER_GAS` of its `ECNetwork` entry: 500 gwei on Polygon mainnet and on Polygon Amoy (its `-unsafe` and its PoX 1.0 network included), 1500 on the IoTeX Testnet, 15 on Ethereum Sepolia and 2 on LitVM LiteForge.

The setter takes a positive whole number of gwei as an `int` and raises `ValueError` for anything else; the variable holds one in decimal digits alone, at most 30 of them. Either is the ceiling on whichever of these networks the runner is on. The bloxberg networks send at a fixed gas price and read none of the three.

A transaction whose fee is above the ceiling is not sent: the send raises `FeeCeilingError` (`ethernity_cloud_runner_py.errors`), whose message states the base fee, the fee computed, the ceiling and what set it. So does every send while the variable is the ceiling in force and holds anything but a positive whole number of gwei, or one of more digits than Python's `int()` converts; that message names the variable and its value. A faucet draw, a token approval or a DO request that is refused is not tried again: the run ends at once in `ERROR` with the message as `last_error`, and `run_session()` raises the error, as a session's `send_input()` and `close()` do for their rows. The approval of an order, which the placed order waits for, is tried again five seconds after a refusal, each refusal told, while the order's end lies far enough ahead; a ceiling raised with `set_max_fee_per_gas` meanwhile holds from the next try. A rejection of an order or a cancel of a request that is refused ends the run with the message and the request, which holds its escrow until `cancel_request(id)` returns it; `run_session()` raises a `RequestError` of that request with the same text, the refusal its cause, as it raises every error of its wait for a node and of its approval that names no request. The ceiling set is that of every protocol contract of the runner from its next send on: the one the runner holds, the one a run in progress began with and the one each session handle was made with, when `connect()` was called since. With the default on Polygon mainnet and on Polygon Amoy, whose priority fee is 32 gwei, a base fee up to 425.45 gwei is sent, and one of 426 gwei is refused with:

```
The network's base fee is 426 gwei; the maxFeePerGas computed for the transaction, 500.6 gwei (the base fee plus 10 %, plus the priority fee of 32 gwei), is above the fee ceiling of 500 gwei (the network's default), so the transaction was not sent. To send at this fee, raise the ceiling with EthernityCloudRunner.set_max_fee_per_gas(gwei) or, where that was not called, with the environment variable ECLD_MAX_FEE_PER_GAS (a whole number of gwei).
```

### Storage and the result read

A run's and a session's files (the sealed challenge, code, input and session inputs) are added to a Kubo RPC API of the application's own, which `set_storage_ipfs(url, token)` names before `run()`: one of your own, or the public API `https://ipfs.ethernity.cloud/api/v0` with a writer token as `token`, which the runner sends verbatim as the `Authorization` header of every request. No payload intake serves a network of this release: without such an API, or with `set_public_intake()`, `run()` and `run_session()` are refused before anything is sent, with a message that names `set_storage_ipfs`, and a session handle's `send_input()` seals and sends nothing.

An add goes out in chunks of 256 KiB; it ends once the API has taken no chunk for 10 minutes, and an upload whose bytes run on a slow line is not ended. An answer of 408, 409, 429 or 5xx is tried again five seconds later, and every other 4xx is the API's refusal: 401 or 403 says the API's add takes a writer token. The CID the API answers is held to the runner's own: another one refuses the run, and nothing names the file.

A result's `result.txt` is asked of the caller's own API's `cat` first, then of the network's gateway (`https://ipfs.ethernity.cloud/ipfs` where its entry names none) and of `https://ipfs.io/ipfs`, without credentials, each request abandoned after 60 seconds; bytes that do not give the CID the stored result names are an endpoint's not serving it, and the next is asked. The rounds go on until two hours of chain time after the result; then the result is given with its code, and `attach_task(order_id)` reads its text later.

### The state registry

A dApp's states stand in the state registry its network's PoX names (`stateRegistryAddress()`, one registry a PoX, read by the check before a run with the other contracts the PoX names); no table of the runner names one. The runner reads it on its own provider, so it needs a connected runner, and every read takes the head first and names that block. A state of an ESR wallet and a key is the kind and the digest of its pointer, its version and the block of its last commit; the key is keccak256 of its UTF-8 text as the JavaScript runner's `TextEncoder` writes it (`state_registry.key_hash`: a pair of surrogates the character it stands for, every other surrogate U+FFFD), so no key ends a read; the CID is rebuilt from the pointer (`ipfs.pointer_cid`: kind 1 a CIDv0, 2 a CIDv1 of codec raw, 3 a CIDv1 of codec dag-pb, each in its canonical spelling, which `ipfs.cid_pointer` holds a text to).

- `runner.esr_version(key, enclave_wallet=None)` answers `{"wallet", "version", "cid", "committed_block"}`: version 0, no CID and block 0 for a key never committed. Without `enclave_wallet` the wallet is the one the results of the last run's securelock named.
- `runner.esr_nonce(key, enclave_wallet=None)` answers `{"wallet", "nonce"}`, the nonce the version `getState` gives: the idempotency number of the key's next save is that and 1, and a save under any other number ends under task code 36.
- `runner.esr_wait_for_version(key, since_version, enclave_wallet=None, timeout=120.0, interval=2.0)` reads the state at the head once a round, every `interval` seconds, until its version is above `since_version`, and answers it as `esr_version` does; the pauses and the time-out are the runner's steady clock, and `TimeoutError` ends it (`The state of "<key>" did not pass version <v> within <timeout> s`). A read of a round that fails, whatever the failure, is told at DEBUG (`The state of "<key>" was not read (<message>)`) and made again at the next round; a runner that holds no protocol contract (one `close()` closed during the wait among them), a PoX that names no registry and a PoX the check refuses end the wait at that round.

Each of `esr_read`, `esr_version`, `esr_nonce` and `esr_wait_for_version` refuses a key that is no string, or the empty string, with `TypeError` before anything is read (`esr_version takes a key, a string of one character or more, not int`), and reads a key it takes with its pairs of surrogates joined. `esr_version()` and `esr_nonce()` ask a read the RPC does not serve again (three times, two seconds apart), and every read at a block the answering replica does not hold is asked again at that block. A PoX whose `stateRegistryAddress()` is the zero address names no registry: every read of a state there raises `state_registry.NoStateRegistry`, `The PoX <pox> names no state registry: its stateRegistryAddress() is the zero address until setStateRegistry links one. No state is read.`, and is not asked again.

### What a result carries of states

A result's `esr` (`get_result()["result_esr"]`) is the program's text: `{"wallet", "entries"}`, each entry `{"key", "version", "cid"}` and, where the program attached it, `"state"`, as the securelocks of both SDKs write it; the trustedzones pass it on unread, and nothing outside the enclave holds an entry's `state` to its `cid`. A save lands with an output row of its order, and the state registry can pass it over (another order saved the key first) or a node can leave the row unsent: a result of code 0 does not say that its states stand. So the runner holds each entry to the chain and gives `get_result()["result_states"]`, one item an entry, in their order: `key`, `version` and `cid` as the result holds them, `standing`, `registry_version` and `registry_cid` (the registry's state of the key at the block the result was read at, at or above the result's block), `refused_rows` and `why`. The standing is one of:

- `saved`: the registry's pointer of the wallet and the key is the entry's cid (an entry of version 0 with no cid: the registry answers version 0). Only a saved entry that holds a `state` enters the state cache;
- `replaced`: the pointer is another, and the key's own chain, read back from its last commit one block at a time (`StateCommitted` and its `previousKeyBlock`, at most 256 commits), holds a commit of the entry's version with the entry's cid: the state stood, and a later save took its place;
- `refused`: a `CommitRefused` of the order names the wallet and the key, read from the session's start block to the result's block; `refused_rows` names the output rows the PoX passed the save over in;
- `unsaved`: none of the three, also where the key's chain is longer than the 256 commits read.

Each entry that is not saved is told once, with its key as the string literal `JSON.stringify` writes of it (`state_registry.key_literal`: `"counter"`, a surrogate in no pair as its escape `"\ud800"`), the version the result gives and the version the registry holds. The registry is read only for a result that names an entry and whose wallet is in its form: a result that names no state reads none of the contracts the PoX names. An entry is a state only where its key is a string, its version a whole number of 0 to 2^64 - 1 (a boolean, a text, a fraction and `5.0` are none), its cid a CID of a pointer kind in its canonical spelling, or none at version 0 alone, and the wallet 0x and 40 hex digits; any other entry, every entry past the first 256 of a result (the run says so once), and every entry on a PoX that names no state registry has no standing (`None`), `why` saying which. A result whose `esr` is `null`, or holds no list of entries, gives `[]`. A whole-number literal of the result's data of more than 4,300 digits (`state_cache.INT_TEXT_DIGITS`, the digits Python converts to and from text) stands in `result_data` as its text, so the whole result passes `json.dumps`.

`esr_read(key, ...)` serves a cached entry where its cid is the registry's at the head; where a cid is missing on either side the versions decide. Otherwise it runs the state-fetch task, whose payload is `ecld.fetch(<key>)`, the key written as the string literal `JSON.stringify` writes (`json.dumps(key, ensure_ascii=False)` of the key, a surrogate in no pair as its escape: `ecld.fetch("profile-7")`), one text that the securelocks of both SDKs take, so any key, one with a quote, a backslash, a line end or a character outside ASCII among them, is one string; a `read_code` the caller gives is the payload as it stands. A free check that fails is told at DEBUG (`esr_read free check failed (<message>); running task`) and the task runs. The entry of the task's result is held to the chain as every result's: the answer's `standing` is that entry's (`saved` for a cached entry served by its cid or version), and only a saved one is cached. In LOCAL mode no chain is read: every `esr_read` runs the task, a result's entries have no standing, and its states are cached as it states them.

### A plain task's rows

A task's saves land in output rows of its order, numbered from 0, and its result states them as a session's states its own. Of a result whose every test stands and that holds field 11 (`0f` for a plain task, a session's status for a session), `get_result()` and a session's summary give `outputs_counted` (field 10, the count of the rows the run staged, an `int` of at most 2^32 - 1), `output_head` (field 9, their head: the start head folded over them, 64 lower-case hex digits) and `landed_at` (field 15, the time the last of them landed, an `int`); each is `None` where its field is outside its form, and all three are `None` on every other result, a cancelled order's without a result among them. The PoX takes a result only with a cover of the session's count and head, so fields 10 and 9 are held to the order's session (`sessionOf`'s `outputs` and `outputHead`) at the block the result is read at: a difference is told (`Order <n>: the result counts <count> output rows with the head <head>, and the order's session holds <outputs> with the head <head>: its node posted a cover other than the result's. Nothing else of the result changes.`), and the result stands as read. An end whose row sends the task again (a 39 of an answer not on the chain within its limit among them) is not sent again where the order's session holds a row: its saves stand.
