using System;
using System.Threading;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Owns the two rings, the sender thread and the transports.
    ///
    /// The main thread only serializes and publishes; it never blocks on the network. A full ring
    /// drops and counts, which is the correct trade for a 30 Hz lossy state channel.
    /// </summary>
    public sealed class TelemetrySender : IDisposable
    {
        private readonly MessageRing _lossy;
        private readonly MessageRing _reliable;
        private readonly ISender _lossySender;
        private readonly ISender _reliableSender;
        private readonly AutoResetEvent _wake = new AutoResetEvent(false);
        private Thread _thread;
        private volatile bool _running;

        public TelemetrySender(
            ISender lossySender,
            ISender reliableSender,
            int ringCapacity = 256,
            int messageBytes = 8192)
        {
            if (lossySender == null)
            {
                throw new ArgumentNullException("lossySender");
            }

            if (reliableSender == null)
            {
                throw new ArgumentNullException("reliableSender");
            }

            _lossySender = lossySender;
            _reliableSender = reliableSender;
            _lossy = new MessageRing(ringCapacity, messageBytes);
            _reliable = new MessageRing(Math.Max(16, ringCapacity / 4), messageBytes);
        }

        public long DroppedState
        {
            get { return _lossy.Dropped; }
        }

        public long DroppedReliable
        {
            get { return _reliable.Dropped; }
        }

        public string Describe()
        {
            return _lossySender.Describe() + " / " + _reliableSender.Describe();
        }

        public void Start()
        {
            if (_running)
            {
                return;
            }

            _running = true;
            _thread = new Thread(Loop);
            _thread.IsBackground = true;
            _thread.Name = "GameTester-telemetry";
            _thread.Start();
        }

        public bool PublishState(JsonWriter writer)
        {
            bool ok = _lossy.TryPublish(writer);
            if (ok)
            {
                _wake.Set();
            }

            return ok;
        }

        public bool PublishReliable(JsonWriter writer)
        {
            bool ok = _reliable.TryPublish(writer);
            if (ok)
            {
                _wake.Set();
            }

            return ok;
        }

        /// <summary>Best-effort drain with a deadline; used for `bye` before shutdown.</summary>
        public bool Flush(int timeoutMs)
        {
            DateTime deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
            _wake.Set();
            while (DateTime.UtcNow < deadline)
            {
                if (_lossy.Pending == 0 && _reliable.Pending == 0)
                {
                    return true;
                }

                Thread.Sleep(2);
            }

            return _lossy.Pending == 0 && _reliable.Pending == 0;
        }

        public void Dispose()
        {
            _running = false;
            _wake.Set();

            Thread thread = _thread;
            _thread = null;
            if (thread != null)
            {
                thread.Join(250);
            }

            Drain(_lossy, _lossySender);
            Drain(_reliable, _reliableSender);

            _lossySender.Dispose();
            _reliableSender.Dispose();
            _wake.Dispose();
        }

        private void Loop()
        {
            while (_running)
            {
                bool worked = Drain(_lossy, _lossySender);
                worked |= Drain(_reliable, _reliableSender);

                if (!worked)
                {
                    _wake.WaitOne(50);
                }
            }
        }

        private static bool Drain(MessageRing ring, ISender sender)
        {
            bool worked = false;
            byte[] buffer;
            while (ring.TryTake(out buffer))
            {
                worked = true;
                int length = MessageRing.ReadLength(buffer);
                sender.Send(buffer, MessageRing.HeaderBytes, length);
                ring.Return(buffer);
            }

            return worked;
        }
    }
}
