// GameTester telemetry core — standard C++17, no Unreal types.
//
// The Unreal adapter (USTRUCTs, FSocket transport, tick pump) sits on top of this layer. Keeping
// the wire format here means the exact bytes Unreal sends can be compiled and validated outside the
// engine, which is the only practical way to test a plugin without a UE install in CI.
//
// Rules:
//  * no exceptions, no RTTI, no STL containers, no dynamic allocation;
//  * strings are UTF-8 and must outlive the write call;
//  * fixed capacities mirror the protocol caps (64 entities, 16 affordances).

#pragma once

#include <cstdint>

namespace GameTesterCore
{
    constexpr int32_t kProtocolVersion = 1;
    constexpr const char* kSchemaHash = "a91c3f";
    constexpr int32_t kMaxEntities = 64;
    constexpr int32_t kMaxAffordances = 16;

    // -- JSON -------------------------------------------------------------------------

    class JsonWriter
    {
    public:
        JsonWriter(char* buffer, int32_t capacity);

        void Reset();

        void StartObject(const char* name = nullptr);
        void EndObject();
        void StartArray(const char* name = nullptr);
        void EndArray();
        void Property(const char* name);

        void String(const char* value);
        void Number(int64_t value);
        void Number(double value, int32_t decimals = 3);
        void Bool(bool value);
        void Null();

        bool Overflowed() const { return Overflowed_; }
        int32_t Length() const { return Length_; }
        const char* Data() const { return Buffer_; }

    private:
        enum class Kind : uint8_t
        {
            Object = 1,
            Array = 2
        };

        void Push(Kind kind);
        void Pop(Kind expected);
        void BeforeValue();
        void AfterValue();
        void Raw(char value);
        void WriteAscii(const char* text);
        void WriteQuoted(const char* text);
        void WriteLong(int64_t value);
        void WriteUnsigned(uint64_t value);
        void WriteDouble(double value, int32_t decimals);

        char* Buffer_;
        int32_t Capacity_;
        int32_t Length_ = 0;
        bool Overflowed_ = false;

        Kind Kinds_[16] = {};
        int32_t Counts_[16] = {};
        int32_t Depth_ = 0;
        char Scratch_[24] = {};
    };

    // -- model ------------------------------------------------------------------------

    struct Vec2
    {
        double X = 0.0;
        double Y = 0.0;
    };

    struct PlayerState
    {
        Vec2 Position;
        Vec2 Velocity;
        bool bHasVelocity = false;
        double Hp = 0.0;
        int32_t Gold = 0;
        bool bHasGold = false;
    };

    struct EntityState
    {
        int32_t Id = 0;
        const char* Type = nullptr;
        Vec2 Position;
        Vec2 Velocity;
        bool bHasVelocity = false;
        double HitRadius = 0.0;
        int32_t TtlMs = 0;
        bool bHasTtl = false;
        const char* State = nullptr;
    };

    struct UiAffordance
    {
        const char* Id = nullptr;
        const char* Label = nullptr;
        double X = 0.0;
        double Y = 0.0;
        double Width = 0.0;
        double Height = 0.0;
        bool bEnabled = true;
    };

    struct StateSnapshot
    {
        const char* Scene = nullptr;
        const char* State = nullptr;
        const char* Screen = nullptr;
        PlayerState Player;
        EntityState Entities[kMaxEntities];
        int32_t EntityCount = 0;
        UiAffordance Affordances[kMaxAffordances];
        int32_t AffordanceCount = 0;

        void Reset();
    };

    struct Capabilities
    {
        bool bEntities = true;
        bool bEntityVelocity = true;
        bool bEntityHitbox = true;
        bool bUiAffordances = true;
        bool bFrameTiming = true;
        bool bInputEcho = true;
        bool bMarks = true;
        bool bRngSeed = false;
        int32_t MaxEntities = kMaxEntities;
        int32_t StateHz = 30;
        int32_t DisplayWidth = 0;
        int32_t DisplayHeight = 0;
    };

    struct HelloInfo
    {
        const char* Engine = "unreal";
        const char* EngineVersion = "";
        const char* BuildId = "";
        const char* GameVersion = "";
        const char* Variant = "B";
        int32_t Seed = 0;
        int64_t UptimeMs = 0;
        int64_t UtcMs = 0;
        const char* Abi = "";
        int32_t ApiLevel = 0;
        const char* Device = "";
    };

    struct PerfSample
    {
        double FrameMs = 0.0;
        double Fps = 0.0;
        double CpuMs = 0.0;
        double GpuMs = 0.0;
        int32_t DrawCalls = 0;
        int32_t Tris = 0;
        double MemMb = 0.0;
    };

    struct TouchEcho
    {
        int32_t Pointer = 0;
        double X = 0.0;
        double Y = 0.0;
        int64_t EventTimeMs = 0;
    };

    // -- protocol ---------------------------------------------------------------------

    void WriteHello(JsonWriter& writer, const HelloInfo& hello);
    void WriteCapabilities(JsonWriter& writer, const Capabilities& capabilities);
    void WriteState(JsonWriter& writer, const StateSnapshot& snapshot, int64_t tMonotonicMs);
    void WritePerf(JsonWriter& writer, const PerfSample& perf, int64_t tMonotonicMs);
    void WriteEvent(JsonWriter& writer, const char* event, const char* level, double durationMs, int64_t tMonotonicMs);
    void WriteMark(JsonWriter& writer, const char* label, const char* note, int64_t tMonotonicMs);
    void WriteInputEcho(JsonWriter& writer, const char* action, const TouchEcho& echo);
    void WriteAssert(JsonWriter& writer, const char* id, bool ok, const char* message, const char* severity, int64_t tMonotonicMs);
    void WriteBye(JsonWriter& writer, int64_t tMonotonicMs);
}
