"""One read of a session handle at a time: two threads that poll at once each
give what is new, and every position is given once; on_output gives each
output to its callback from a thread of its own, tells a callback that
raises, and stops where the function it answers is called. The rows and
objects are spec/output-seal.json's; the chain is the stand-in
(session_world.py)."""
import threading

from session_world import session_world, texts
from suite2_reference import hexbytes, spec


def _world(monkeypatch):
    os_ = spec("output-seal.json")
    w = session_world(monkeypatch, spec("session-rows.json"),
                      spec("capability-record.json")["trustedzoneKey"]["publicKeyPem"],
                      seed=hexbytes(spec("challenge-blob.json")["vectors"]["resultKey"]["seed"]))
    w.start()
    w.rows = [vector for vector in os_["vectors"]["rows"] if vector["position"] <= 2]
    for vector in w.rows:
        w.output(hexbytes(vector["row"]["row"]), hexbytes(vector["row"]["signature"]))
        w.kubo.serve(vector["pointer"]["cid"], vector["storedObject"].encode("ascii"))
    w.mine()
    return w


def test_two_threads_polling_at_once_give_every_position_once(monkeypatch):
    w = _world(monkeypatch)
    given, start = [], threading.Barrier(2)

    def poll():
        start.wait(5)
        given.extend(output["position"] for output in w.session.poll_outputs())

    threads = [threading.Thread(target=poll) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(given) == [0, 1, 2]
    assert w.session.poll_outputs() == []


def test_on_output_gives_each_output_once_from_a_thread_tells_a_callback_that_raises_and_stops(monkeypatch):
    w = _world(monkeypatch)
    w.chain.every = None
    delivered, three = [], threading.Event()

    def callback(output):
        delivered.append(output["position"])
        if len(delivered) == 3:
            three.set()
        if output["position"] == 1:
            raise ValueError("the callback's own error")

    stop = w.session.on_output(callback)
    assert three.wait(30)
    stop()
    assert delivered == [0, 1, 2]
    assert "Session output callback failed: the callback's own error" in texts(w)
