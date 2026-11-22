#include "Core/GameTesterCore.h"

namespace GameTesterCore
{
    JsonWriter::JsonWriter(char* buffer, int32_t capacity)
        : Buffer_(buffer)
        , Capacity_(capacity > 0 ? capacity : 0)
    {
    }

    void JsonWriter::Reset()
    {
        Length_ = 0;
        Depth_ = 0;
        Overflowed_ = false;
        for (int32_t index = 0; index < 16; ++index)
        {
            Kinds_[index] = Kind::Object;
            Counts_[index] = 0;
        }
    }

    // -- containers -------------------------------------------------------------------

    void JsonWriter::StartObject(const char* name)
    {
        if (name != nullptr)
        {
            Property(name);
        }

        BeforeValue();
        Raw('{');
        Push(Kind::Object);
    }

    void JsonWriter::EndObject()
    {
        Pop(Kind::Object);
        Raw('}');
        AfterValue();
    }

    void JsonWriter::StartArray(const char* name)
    {
        if (name != nullptr)
        {
            Property(name);
        }

        BeforeValue();
        Raw('[');
        Push(Kind::Array);
    }

    void JsonWriter::EndArray()
    {
        Pop(Kind::Array);
        Raw(']');
        AfterValue();
    }

    void JsonWriter::Property(const char* name)
    {
        if (Depth_ == 0 || Kinds_[Depth_ - 1] != Kind::Object || name == nullptr)
        {
            Overflowed_ = true;
            return;
        }

        if (Counts_[Depth_ - 1] > 0)
        {
            Raw(',');
        }

        WriteQuoted(name);
        Raw(':');
    }

    // -- values -----------------------------------------------------------------------

    void JsonWriter::String(const char* value)
    {
        BeforeValue();
        if (value == nullptr)
        {
            WriteAscii("null");
        }
        else
        {
            WriteQuoted(value);
        }

        AfterValue();
    }

    void JsonWriter::Number(int64_t value)
    {
        BeforeValue();
        WriteLong(value);
        AfterValue();
    }

    void JsonWriter::Number(double value, int32_t decimals)
    {
        BeforeValue();
        WriteDouble(value, decimals);
        AfterValue();
    }

    void JsonWriter::Bool(bool value)
    {
        BeforeValue();
        WriteAscii(value ? "true" : "false");
        AfterValue();
    }

    void JsonWriter::Null()
    {
        BeforeValue();
        WriteAscii("null");
        AfterValue();
    }

    // -- plumbing ---------------------------------------------------------------------

    void JsonWriter::Push(Kind kind)
    {
        if (Depth_ >= 16)
        {
            Overflowed_ = true;
            return;
        }

        Kinds_[Depth_] = kind;
        Counts_[Depth_] = 0;
        ++Depth_;
    }

    void JsonWriter::Pop(Kind expected)
    {
        if (Depth_ == 0 || Kinds_[Depth_ - 1] != expected)
        {
            Overflowed_ = true;
            return;
        }

        --Depth_;
    }

    void JsonWriter::BeforeValue()
    {
        if (Depth_ > 0 && Kinds_[Depth_ - 1] == Kind::Array && Counts_[Depth_ - 1] > 0)
        {
            Raw(',');
        }
    }

    void JsonWriter::AfterValue()
    {
        if (Depth_ > 0)
        {
            ++Counts_[Depth_ - 1];
        }
    }

    void JsonWriter::Raw(char value)
    {
        if (Length_ >= Capacity_)
        {
            Overflowed_ = true;
            return;
        }

        Buffer_[Length_++] = value;
    }

    void JsonWriter::WriteAscii(const char* text)
    {
        if (text == nullptr)
        {
            return;
        }

        while (*text != '\0')
        {
            Raw(*text++);
        }
    }

    void JsonWriter::WriteLong(int64_t value)
    {
        if (value == 0)
        {
            Raw('0');
            return;
        }

        const bool negative = value < 0;
        const uint64_t magnitude = negative
            ? static_cast<uint64_t>(-(value + 1)) + 1ULL
            : static_cast<uint64_t>(value);

        if (negative)
        {
            Raw('-');
        }

        WriteUnsigned(magnitude);
    }

    void JsonWriter::WriteUnsigned(uint64_t value)
    {
        if (value == 0)
        {
            Raw('0');
            return;
        }

        int32_t index = 24;
        while (value > 0 && index > 0)
        {
            Scratch_[--index] = static_cast<char>('0' + static_cast<char>(value % 10ULL));
            value /= 10ULL;
        }

        for (; index < 24; ++index)
        {
            Raw(Scratch_[index]);
        }
    }

    void JsonWriter::WriteDouble(double value, int32_t decimals)
    {
        // NaN and infinities are not valid JSON.
        if (value != value || value > 1.0e308 || value < -1.0e308)
        {
            Raw('0');
            return;
        }

        if (decimals < 0)
        {
            decimals = 0;
        }
        else if (decimals > 6)
        {
            decimals = 6;
        }

        if (value < 0.0)
        {
            Raw('-');
            value = -value;
        }

        double scale = 1.0;
        for (int32_t index = 0; index < decimals; ++index)
        {
            scale *= 10.0;
        }

        const double scaledValue = value * scale;
        if (scaledValue >= 9.0e18)
        {
            WriteAscii("1e18");
            return;
        }

        const uint64_t scaled = static_cast<uint64_t>(scaledValue + 0.5);
        const uint64_t whole = scaled / static_cast<uint64_t>(scale);
        const uint64_t fraction = scaled % static_cast<uint64_t>(scale);

        WriteUnsigned(whole);

        if (decimals > 0)
        {
            Raw('.');
            uint64_t divisor = static_cast<uint64_t>(scale) / 10ULL;
            for (int32_t index = 0; index < decimals; ++index)
            {
                const char digit = static_cast<char>('0' + static_cast<char>((fraction / divisor) % 10ULL));
                Raw(digit);
                if (divisor > 1ULL)
                {
                    divisor /= 10ULL;
                }
            }
        }
    }

    void JsonWriter::WriteQuoted(const char* text)
    {
        Raw('"');
        if (text != nullptr)
        {
            while (*text != '\0')
            {
                const char value = *text++;
                switch (value)
                {
                case '"':
                    Raw('\\');
                    Raw('"');
                    break;
                case '\\':
                    Raw('\\');
                    Raw('\\');
                    break;
                case '\n':
                    Raw('\\');
                    Raw('n');
                    break;
                case '\r':
                    Raw('\\');
                    Raw('r');
                    break;
                case '\t':
                    Raw('\\');
                    Raw('t');
                    break;
                case '\b':
                    Raw('\\');
                    Raw('b');
                    break;
                case '\f':
                    Raw('\\');
                    Raw('f');
                    break;
                default:
                    if (static_cast<unsigned char>(value) < 0x20)
                    {
                        // Control characters become \u00XX. Bytes >= 0x80 pass through as UTF-8,
                        // which is valid JSON and preserves multi-byte text.
                        static const char* Hex = "0123456789abcdef";
                        Raw('\\');
                        Raw('u');
                        Raw('0');
                        Raw('0');
                        Raw(Hex[(static_cast<unsigned char>(value) >> 4) & 0xF]);
                        Raw(Hex[static_cast<unsigned char>(value) & 0xF]);
                    }
                    else
                    {
                        Raw(value);
                    }
                    break;
                }
            }
        }

        Raw('"');
    }
}
