using System;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Allocation-free JSON writer over a caller-owned byte buffer.
    ///
    /// Deliberately avoids <c>Span</c>, <c>System.Text.Json</c> and string formatting so the same
    /// source compiles on Unity's .NET Standard 2.1 profile and inside the plain .NET validation
    /// harness. Non-ASCII characters are escaped as <c>\uXXXX</c>, which keeps the writer
    /// allocation-free and the output valid JSON.
    /// </summary>
    public sealed class JsonWriter
    {
        private const int MaxDepth = 16;

        private enum Kind : byte
        {
            Object = 1,
            Array = 2
        }

        private readonly byte[] _buffer;
        private readonly byte[] _scratch = new byte[24];
        private readonly Kind[] _kinds = new Kind[MaxDepth];
        private readonly int[] _counts = new int[MaxDepth];
        private int _depth;
        private int _length;

        public JsonWriter(int capacity = 4096)
        {
            if (capacity < 64)
            {
                capacity = 64;
            }

            _buffer = new byte[capacity];
        }

        public byte[] Buffer
        {
            get { return _buffer; }
        }

        public int Length
        {
            get { return _length; }
        }

        /// <summary>True when a write exceeded the buffer; the message must be discarded.</summary>
        public bool Overflowed { get; private set; }

        public void Reset()
        {
            _length = 0;
            _depth = 0;
            Overflowed = false;
            Array.Clear(_counts, 0, MaxDepth);
        }

        // -- containers ------------------------------------------------------------------

        public void StartObject(string name = null)
        {
            if (name != null)
            {
                Property(name);
            }

            BeforeValue();
            Raw((byte)'{');
            Push(Kind.Object);
        }

        public void EndObject()
        {
            Pop(Kind.Object);
            Raw((byte)'}');
            AfterValue();
        }

        public void StartArray(string name = null)
        {
            if (name != null)
            {
                Property(name);
            }

            BeforeValue();
            Raw((byte)'[');
            Push(Kind.Array);
        }

        public void EndArray()
        {
            Pop(Kind.Array);
            Raw((byte)']');
            AfterValue();
        }

        /// <summary>Writes an object key. The next call must write its value.</summary>
        public void Property(string name)
        {
            if (_depth == 0 || _kinds[_depth - 1] != Kind.Object)
            {
                throw new InvalidOperationException("Property() requires an open object.");
            }

            if (name == null)
            {
                throw new ArgumentNullException("name");
            }

            if (_counts[_depth - 1] > 0)
            {
                Raw((byte)',');
            }

            WriteQuoted(name);
            Raw((byte)':');
        }

        // -- values ----------------------------------------------------------------------

        public void String(string value)
        {
            BeforeValue();
            if (value == null)
            {
                WriteNull();
            }
            else
            {
                WriteQuoted(value);
            }

            AfterValue();
        }

        public void Number(long value)
        {
            BeforeValue();
            WriteLong(value);
            AfterValue();
        }

        public void Number(double value)
        {
            Number(value, 3);
        }

        public void Number(double value, int decimals)
        {
            BeforeValue();
            WriteDouble(value, decimals);
            AfterValue();
        }

        public void Bool(bool value)
        {
            BeforeValue();
            WriteAscii(value ? "true" : "false");
            AfterValue();
        }

        public void Null()
        {
            BeforeValue();
            WriteNull();
            AfterValue();
        }

        // -- plumbing --------------------------------------------------------------------

        private void Push(Kind kind)
        {
            if (_depth >= MaxDepth)
            {
                throw new InvalidOperationException("JSON nesting is too deep.");
            }

            _kinds[_depth] = kind;
            _counts[_depth] = 0;
            _depth++;
        }

        private void Pop(Kind expected)
        {
            if (_depth == 0 || _kinds[_depth - 1] != expected)
            {
                throw new InvalidOperationException("Mismatched JSON container.");
            }

            _depth--;
        }

        private void BeforeValue()
        {
            if (_depth == 0)
            {
                return;
            }

            if (_kinds[_depth - 1] == Kind.Array && _counts[_depth - 1] > 0)
            {
                Raw((byte)',');
            }
        }

        private void AfterValue()
        {
            if (_depth > 0)
            {
                _counts[_depth - 1]++;
            }
        }

        private void Raw(byte value)
        {
            if (_length >= _buffer.Length)
            {
                Overflowed = true;
                return;
            }

            _buffer[_length++] = value;
        }

        private void WriteAscii(string value)
        {
            for (int i = 0; i < value.Length; i++)
            {
                Raw((byte)value[i]);
            }
        }

        private void WriteNull()
        {
            WriteAscii("null");
        }

        private void WriteLong(long value)
        {
            if (value == 0)
            {
                Raw((byte)'0');
                return;
            }

            bool negative = value < 0;
            ulong magnitude = negative ? (ulong)(-(value + 1)) + 1UL : (ulong)value;

            if (negative)
            {
                Raw((byte)'-');
            }

            WriteUnsigned(magnitude);
        }

        private void WriteUnsigned(ulong value)
        {
            if (value == 0)
            {
                Raw((byte)'0');
                return;
            }

            int index = _scratch.Length;
            while (value > 0 && index > 0)
            {
                _scratch[--index] = (byte)('0' + (int)(value % 10UL));
                value /= 10UL;
            }

            for (; index < _scratch.Length; index++)
            {
                Raw(_scratch[index]);
            }
        }

        private void WriteDouble(double value, int decimals)
        {
            if (double.IsNaN(value) || double.IsInfinity(value))
            {
                Raw((byte)'0');
                return;
            }

            if (decimals < 0)
            {
                decimals = 0;
            }

            if (decimals > 6)
            {
                decimals = 6;
            }

            if (value < 0)
            {
                Raw((byte)'-');
                value = -value;
            }

            double scale = 1.0;
            for (int i = 0; i < decimals; i++)
            {
                scale *= 10.0;
            }

            double rounded = Math.Round(value * scale, MidpointRounding.AwayFromZero);
            if (rounded >= 9.0e18)
            {
                WriteAscii("1e18");
                return;
            }

            ulong scaled = (ulong)rounded;
            ulong whole = scaled / (ulong)scale;
            ulong fraction = scaled % (ulong)scale;

            WriteUnsigned(whole);

            if (decimals > 0)
            {
                Raw((byte)'.');
                ulong divisor = (ulong)scale / 10UL;
                for (int i = 0; i < decimals; i++)
                {
                    Raw((byte)('0' + (int)((fraction / divisor) % 10UL)));
                    if (divisor > 1UL)
                    {
                        divisor /= 10UL;
                    }
                }
            }
        }

        // -- string escaping -------------------------------------------------------------

        private void WriteQuoted(string value)
        {
            Raw((byte)'"');
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                switch (c)
                {
                    case '"':
                        Raw((byte)'\\');
                        Raw((byte)'"');
                        break;
                    case '\\':
                        Raw((byte)'\\');
                        Raw((byte)'\\');
                        break;
                    case '\n':
                        Raw((byte)'\\');
                        Raw((byte)'n');
                        break;
                    case '\r':
                        Raw((byte)'\\');
                        Raw((byte)'r');
                        break;
                    case '\t':
                        Raw((byte)'\\');
                        Raw((byte)'t');
                        break;
                    case '\b':
                        Raw((byte)'\\');
                        Raw((byte)'b');
                        break;
                    case '\f':
                        Raw((byte)'\\');
                        Raw((byte)'f');
                        break;
                    default:
                        if (c < 0x20 || c > 0x7E)
                        {
                            WriteUnicodeEscape(c);
                        }
                        else
                        {
                            Raw((byte)c);
                        }

                        break;
                }
            }

            Raw((byte)'"');
        }

        private void WriteUnicodeEscape(char value)
        {
            Raw((byte)'\\');
            Raw((byte)'u');
            for (int shift = 12; shift >= 0; shift -= 4)
            {
                int digit = (value >> shift) & 0xF;
                Raw((byte)(digit < 10 ? '0' + digit : 'a' + (digit - 10)));
            }
        }

    }
}
