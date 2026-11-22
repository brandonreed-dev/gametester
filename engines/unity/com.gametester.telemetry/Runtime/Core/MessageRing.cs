using System;
using System.Collections.Concurrent;
using System.Threading;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Bounded, allocation-free-after-warmup hand-off between the main thread and the sender
    /// thread. Each message is stored as a 4-byte little-endian length followed by the payload, so
    /// pooled buffers carry their own size.
    ///
    /// The producer never blocks: a full ring drops the message and increments <see cref="Dropped"/>.
    /// State is lossy by design; reliable messages have their own ring.
    /// </summary>
    public sealed class MessageRing
    {
        public const int HeaderBytes = 4;

        private readonly BlockingCollection<byte[]> _queue;
        private readonly ConcurrentBag<byte[]> _pool = new ConcurrentBag<byte[]>();
        private readonly int _bufferBytes;
        private long _dropped;
        private long _published;
        private long _oversize;

        public MessageRing(int capacity = 256, int bufferBytes = 8192)
        {
            if (capacity < 1)
            {
                throw new ArgumentOutOfRangeException("capacity");
            }

            if (bufferBytes < HeaderBytes + 64)
            {
                throw new ArgumentOutOfRangeException("bufferBytes");
            }

            _queue = new BlockingCollection<byte[]>(capacity);
            _bufferBytes = bufferBytes;
        }

        public long Dropped
        {
            get { return Interlocked.Read(ref _dropped); }
        }

        public long Published
        {
            get { return Interlocked.Read(ref _published); }
        }

        public long Oversize
        {
            get { return Interlocked.Read(ref _oversize); }
        }

        public int Pending
        {
            get { return _queue.Count; }
        }

        /// <summary>Copies the writer's contents into the ring. Returns false if it was dropped.</summary>
        public bool TryPublish(JsonWriter writer)
        {
            if (writer == null)
            {
                throw new ArgumentNullException("writer");
            }

            if (writer.Overflowed)
            {
                Interlocked.Increment(ref _oversize);
                return false;
            }

            int total = writer.Length + HeaderBytes;
            byte[] buffer;
            if (!_pool.TryTake(out buffer))
            {
                buffer = new byte[_bufferBytes];
            }

            if (total > buffer.Length)
            {
                _pool.Add(buffer);
                Interlocked.Increment(ref _oversize);
                return false;
            }

            buffer[0] = (byte)(writer.Length & 0xFF);
            buffer[1] = (byte)((writer.Length >> 8) & 0xFF);
            buffer[2] = (byte)((writer.Length >> 16) & 0xFF);
            buffer[3] = (byte)((writer.Length >> 24) & 0xFF);
            Buffer.BlockCopy(writer.Buffer, 0, buffer, HeaderBytes, writer.Length);

            if (!_queue.TryAdd(buffer))
            {
                _pool.Add(buffer);
                Interlocked.Increment(ref _dropped);
                return false;
            }

            Interlocked.Increment(ref _published);
            return true;
        }

        public bool TryTake(out byte[] buffer)
        {
            return _queue.TryTake(out buffer);
        }

        public void Return(byte[] buffer)
        {
            if (buffer != null)
            {
                _pool.Add(buffer);
            }
        }

        public static int ReadLength(byte[] buffer)
        {
            return buffer[0] | (buffer[1] << 8) | (buffer[2] << 16) | (buffer[3] << 24);
        }
    }
}
