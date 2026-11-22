using System;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Windowed frame-time statistics with preallocated storage. Percentiles copy into a reusable
    /// scratch array, so a 1 Hz perf message does not allocate.
    /// </summary>
    public sealed class FrameStats
    {
        private readonly float[] _samples;
        private readonly float[] _scratch;
        private int _index;
        private int _count;

        public FrameStats(int window = 256)
        {
            if (window < 8)
            {
                window = 8;
            }

            _samples = new float[window];
            _scratch = new float[window];
        }

        public int Count
        {
            get { return _count; }
        }

        public void Add(float milliseconds)
        {
            if (milliseconds < 0f || float.IsNaN(milliseconds))
            {
                return;
            }

            _samples[_index] = milliseconds;
            _index = (_index + 1) % _samples.Length;
            if (_count < _samples.Length)
            {
                _count++;
            }
        }

        public float Mean()
        {
            if (_count == 0)
            {
                return 0f;
            }

            double sum = 0.0;
            for (int i = 0; i < _count; i++)
            {
                sum += _samples[i];
            }

            return (float)(sum / _count);
        }

        /// <summary>p is 0..100.</summary>
        public float Percentile(float p)
        {
            if (_count == 0)
            {
                return 0f;
            }

            Array.Copy(_samples, _scratch, _count);
            Array.Sort(_scratch, 0, _count);

            if (p <= 0f)
            {
                return _scratch[0];
            }

            if (p >= 100f)
            {
                return _scratch[_count - 1];
            }

            float rank = (p / 100f) * (_count - 1);
            int low = (int)Math.Floor(rank);
            int high = (int)Math.Ceiling(rank);
            if (low == high)
            {
                return _scratch[low];
            }

            float weight = rank - low;
            return _scratch[low] * (1f - weight) + _scratch[high] * weight;
        }

        public float Fps()
        {
            float mean = Mean();
            return mean > 0.0001f ? 1000f / mean : 0f;
        }

        public void Reset()
        {
            _index = 0;
            _count = 0;
        }
    }
}
