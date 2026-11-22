// Compiles the Unreal telemetry core (no UE types) and validates its wire output.
//
// Build:  engines\unreal\validation\build.bat
// Emit:   unreal_validation.exe --emit ..\..\..\build\unreal_samples

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

#include "Core/GameTesterCore.h"

using namespace GameTesterCore;

namespace
{
    int GFailures = 0;

    void Check(const char* name, bool ok, const std::string& detail = std::string())
    {
        if (ok)
        {
            std::printf("PASS  %s\n", name);
        }
        else
        {
            ++GFailures;
            std::printf("FAIL  %s", name);
            if (!detail.empty())
            {
                std::printf(" -> %s", detail.c_str());
            }
            std::printf("\n");
        }
    }

    std::string Text(const JsonWriter& writer)
    {
        return std::string(writer.Data(), static_cast<size_t>(writer.Length()));
    }

    bool Contains(const std::string& haystack, const char* needle)
    {
        return haystack.find(needle) != std::string::npos;
    }

    void ExpectEqual(const char* name, const std::string& expected, const std::string& actual)
    {
        Check(name, expected == actual, "expected <" + expected + "> got <" + actual + ">");
    }

    // -- writer -----------------------------------------------------------------------

    void TestScalarObject()
    {
        char buffer[256];
        JsonWriter writer(buffer, sizeof(buffer));
        writer.StartObject();
        writer.Property("a");
        writer.Number(static_cast<int64_t>(1));
        writer.Property("b");
        writer.String("x");
        writer.Property("c");
        writer.Bool(true);
        writer.Property("d");
        writer.Null();
        writer.EndObject();

        ExpectEqual("json: scalar object", "{\"a\":1,\"b\":\"x\",\"c\":true,\"d\":null}", Text(writer));
    }

    void TestNested()
    {
        char buffer[256];
        JsonWriter writer(buffer, sizeof(buffer));
        writer.StartObject();
        writer.Property("pos");
        writer.StartArray();
        writer.Number(1.5, 1);
        writer.Number(-2.0, 1);
        writer.EndArray();
        writer.Property("items");
        writer.StartArray();
        writer.StartObject();
        writer.Property("id");
        writer.Number(static_cast<int64_t>(7));
        writer.EndObject();
        writer.StartObject();
        writer.Property("id");
        writer.Number(static_cast<int64_t>(8));
        writer.EndObject();
        writer.EndArray();
        writer.EndObject();

        ExpectEqual("json: nested", "{\"pos\":[1.5,-2.0],\"items\":[{\"id\":7},{\"id\":8}]}", Text(writer));
    }

    void TestEscaping()
    {
        char buffer[256];
        JsonWriter writer(buffer, sizeof(buffer));
        writer.StartObject();
        writer.Property("s");
        writer.String("a\"b\\c\n\xC3\xA9");
        writer.EndObject();

        const std::string expected = std::string("{\"s\":\"a\\\"b\\\\c\\n") + "\xC3\xA9" + "\"}";
        ExpectEqual("json: escaping and utf-8", expected, Text(writer));
    }

    void TestNumbers()
    {
        char buffer[256];
        JsonWriter writer(buffer, sizeof(buffer));
        writer.StartArray();
        writer.Number(static_cast<int64_t>(0));
        writer.Number(static_cast<int64_t>(-5));
        writer.Number(9223372036854775807LL);
        writer.Number(12.3456, 2);
        writer.Number(-0.5, 1);
        writer.EndArray();

        ExpectEqual("json: numbers", "[0,-5,9223372036854775807,12.35,-0.5]", Text(writer));
    }

    void TestOverflow()
    {
        char buffer[64];
        JsonWriter writer(buffer, sizeof(buffer));
        writer.StartObject();
        writer.Property("padding");
        writer.String("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx");
        writer.EndObject();

        Check("json: overflow reported", writer.Overflowed());
    }

    // -- message fixtures -------------------------------------------------------------

    HelloInfo MakeHello()
    {
        HelloInfo hello;
        hello.EngineVersion = "5.4.4";
        hello.BuildId = "abc123";
        hello.GameVersion = "0.9.4";
        hello.Variant = "B";
        hello.Seed = 8812;
        hello.UptimeMs = 912340;
        hello.UtcMs = 1763500000000LL;
        hello.Abi = "arm64-v8a";
        hello.ApiLevel = 36;
        hello.Device = "Pixel 8";
        return hello;
    }

    Capabilities MakeCapabilities()
    {
        Capabilities caps;
        caps.StateHz = 30;
        caps.MaxEntities = 64;
        caps.DisplayWidth = 1080;
        caps.DisplayHeight = 2400;
        return caps;
    }

    StateSnapshot MakeState()
    {
        StateSnapshot snapshot;
        snapshot.Reset();
        snapshot.Scene = "conformance";
        snapshot.State = "steady";
        snapshot.Screen = "conformance";

        snapshot.Player.Position = Vec2{1240.0, 880.0};
        snapshot.Player.Velocity = Vec2{0.0, 0.0};
        snapshot.Player.bHasVelocity = true;
        snapshot.Player.Hp = 74.0;
        snapshot.Player.Gold = 320;
        snapshot.Player.bHasGold = true;

        EntityState& entity = snapshot.Entities[0];
        entity.Id = 91;
        entity.Type = "projectile";
        entity.Position = Vec2{900.0, 410.0};
        entity.Velocity = Vec2{-12.4, 3.1};
        entity.bHasVelocity = true;
        entity.HitRadius = 22.0;
        entity.TtlMs = 480;
        entity.bHasTtl = true;
        snapshot.EntityCount = 1;

        UiAffordance& affordance = snapshot.Affordances[0];
        affordance.Id = "btn_pause";
        affordance.Label = "Pause";
        affordance.X = 1180.0;
        affordance.Y = 12.0;
        affordance.Width = 100.0;
        affordance.Height = 100.0;
        affordance.bEnabled = true;
        snapshot.AffordanceCount = 1;

        return snapshot;
    }

    void TestHello()
    {
        char buffer[2048];
        JsonWriter writer(buffer, sizeof(buffer));
        WriteHello(writer, MakeHello());
        const std::string text = Text(writer);

        Check("protocol: hello type", Contains(text, "\"type\":\"hello\""));
        Check("protocol: hello protocol", Contains(text, "\"protocol\":1"));
        Check("protocol: hello engine", Contains(text, "\"engine\":\"unreal\""));
        Check("protocol: hello variant", Contains(text, "\"variant\":\"B\""));
        Check("protocol: hello clock", Contains(text, "\"clock\":{\"uptime_ms\":912340,"));
        Check("protocol: hello target", Contains(text, "\"target\":{\"abi\":\"arm64-v8a\",\"api\":36"));
        Check("protocol: hello has no t_mono_ms", !Contains(text, "t_mono_ms"));
    }

    void TestCapabilities()
    {
        char buffer[2048];
        JsonWriter writer(buffer, sizeof(buffer));
        WriteCapabilities(writer, MakeCapabilities());
        const std::string text = Text(writer);

        Check("protocol: capabilities type", Contains(text, "\"type\":\"capabilities\""));
        Check("protocol: capabilities flags", Contains(text, "\"entities\":true"));
        Check("protocol: capabilities state_hz", Contains(text, "\"state_hz\":30"));
        Check(
            "protocol: capabilities display",
            Contains(text, "\"display\":{\"width\":1080,\"height\":2400}"));
    }

    void TestState()
    {
        char buffer[8192];
        JsonWriter writer(buffer, sizeof(buffer));
        WriteState(writer, MakeState(), 912371);
        const std::string text = Text(writer);

        Check("protocol: state type", Contains(text, "\"type\":\"state\""));
        Check("protocol: state t_mono_ms", Contains(text, "\"t_mono_ms\":912371"));
        Check("protocol: state scene", Contains(text, "\"scene\":\"conformance\""));
        Check("protocol: state player pos", Contains(text, "\"pos\":[1240.00,880.00]"));
        Check("protocol: state gold", Contains(text, "\"res\":{\"gold\":320}"));
        Check("protocol: state entity id", Contains(text, "\"id\":91"));
        Check("protocol: state entity velocity", Contains(text, "\"vel\":[-12.40,3.10]"));
        Check("protocol: state hit radius", Contains(text, "\"r_hit\":22.00"));
        Check("protocol: state ttl", Contains(text, "\"ttl_ms\":480"));
        Check("protocol: state affordance", Contains(text, "\"id\":\"btn_pause\",\"label\":\"Pause\""));
        Check("protocol: state bounds", Contains(text, "\"bounds\":[1180.0,12.0,100.0,100.0]"));
        Check("protocol: state no overflow", !writer.Overflowed());
    }

    void TestOtherMessages()
    {
        char buffer[2048];
        JsonWriter writer(buffer, sizeof(buffer));

        PerfSample perf;
        perf.FrameMs = 16.8;
        perf.Fps = 59.5;
        perf.CpuMs = 9.1;
        perf.GpuMs = 11.2;
        perf.DrawCalls = 143;
        perf.Tris = 210000;
        perf.MemMb = 812.0;
        WritePerf(writer, perf, 912900);
        std::string text = Text(writer);
        Check("protocol: perf", Contains(text, "\"frame_ms\":16.80"));
        Check("protocol: perf draws", Contains(text, "\"draw_calls\":143"));

        writer.Reset();
        WriteMark(writer, "boss_phase_2", "shield dropped", 912900);
        text = Text(writer);
        Check("protocol: mark", Contains(text, "\"label\":\"boss_phase_2\""));
        Check("protocol: mark note", Contains(text, "\"note\":\"shield dropped\""));

        writer.Reset();
        WriteEvent(writer, "level_complete", "level_01", 84210.0, 913400);
        text = Text(writer);
        Check("protocol: event", Contains(text, "\"ev\":\"level_complete\""));
        Check("protocol: event level", Contains(text, "\"level\":\"level_01\""));

        writer.Reset();
        WriteAssert(writer, "gold_never_negative", false, "gold = -12", "high", 913500);
        text = Text(writer);
        Check("protocol: assert", Contains(text, "\"id\":\"gold_never_negative\""));
        Check("protocol: assert false", Contains(text, "\"ok\":false"));
        Check("protocol: assert severity", Contains(text, "\"severity\":\"high\""));

        writer.Reset();
        TouchEcho echo;
        echo.Pointer = 7;
        echo.X = 540.0;
        echo.Y = 1680.0;
        echo.EventTimeMs = 912368;
        WriteInputEcho(writer, "DOWN", echo);
        text = Text(writer);
        Check("protocol: echo", Contains(text, "\"type\":\"input_echo\""));
        Check("protocol: echo action", Contains(text, "\"action\":\"DOWN\""));
        Check("protocol: echo pointer", Contains(text, "\"pointer\":7"));
        Check("protocol: echo time", Contains(text, "\"event_time_ms\":912368"));

        writer.Reset();
        WriteBye(writer, 914000);
        text = Text(writer);
        Check("protocol: bye", Contains(text, "\"type\":\"bye\""));
    }

    bool WriteFile(const std::string& path, const std::string& content)
    {
        std::FILE* file = std::fopen(path.c_str(), "wb");
        if (file == nullptr)
        {
            return false;
        }

        const size_t written = std::fwrite(content.data(), 1, content.size(), file);
        std::fclose(file);
        return written == content.size();
    }

    void EmitSamples(const std::string& directory)
    {
        std::error_code error;
        std::filesystem::create_directories(directory, error);

        char buffer[16384];
        JsonWriter writer(buffer, sizeof(buffer));

        auto emit = [&](const char* name, const std::string& content)
        {
            const std::string label = std::string("emit ") + name;
            const std::string path = directory + "/" + name + ".json";
            Check(label.c_str(), WriteFile(path, content), path);
        };

        writer.Reset();
        WriteHello(writer, MakeHello());
        emit("hello", Text(writer));

        writer.Reset();
        WriteCapabilities(writer, MakeCapabilities());
        emit("capabilities", Text(writer));

        writer.Reset();
        WriteState(writer, MakeState(), 912371);
        emit("state", Text(writer));

        PerfSample perf;
        perf.FrameMs = 16.8;
        perf.Fps = 59.5;
        perf.CpuMs = 9.1;
        perf.GpuMs = 11.2;
        perf.DrawCalls = 143;
        perf.Tris = 210000;
        perf.MemMb = 812.0;
        writer.Reset();
        WritePerf(writer, perf, 912900);
        emit("perf", Text(writer));

        writer.Reset();
        WriteEvent(writer, "level_complete", "level_01", 84210.0, 913400);
        emit("event", Text(writer));

        writer.Reset();
        WriteMark(writer, "boss_phase_2", "shield dropped", 912900);
        emit("mark", Text(writer));

        TouchEcho echo;
        echo.Pointer = 7;
        echo.X = 540.0;
        echo.Y = 1680.0;
        echo.EventTimeMs = 912368;
        writer.Reset();
        WriteInputEcho(writer, "DOWN", echo);
        emit("input_echo", Text(writer));

        writer.Reset();
        WriteAssert(writer, "gold_never_negative", false, "gold = -12 after purchase", "high", 913500);
        emit("assert", Text(writer));

        writer.Reset();
        WriteBye(writer, 914000);
        emit("bye", Text(writer));
    }
}

int main(int argc, char** argv)
{
    if (argc >= 3 && std::strcmp(argv[1], "--emit") == 0)
    {
        EmitSamples(argv[2]);
        return GFailures == 0 ? 0 : 1;
    }

    TestScalarObject();
    TestNested();
    TestEscaping();
    TestNumbers();
    TestOverflow();
    TestHello();
    TestCapabilities();
    TestState();
    TestOtherMessages();

    std::printf("\n%s\n", GFailures == 0 ? "ALL PASS" : "FAILURES");
    return GFailures == 0 ? 0 : 1;
}
