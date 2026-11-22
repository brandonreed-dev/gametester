#include "GameTesterBridge.h"

#include "GameTesterTelemetrySettings.h"
#include "GameTesterTelemetryTypes.h"
#include "GameTesterTransport.h"

#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "HAL/Event.h"
#include "HAL/PlatformMemory.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformProcess.h"
#include "HAL/PlatformProperties.h"
#include "HAL/RunnableThread.h"
#include "Misc/App.h"
#include "Misc/DateTime.h"
#include "Misc/EngineVersion.h"
#include "Containers/StringConv.h"

namespace
{
    void ToUtf8(const FString& In, char* Out, int32 OutSize)
    {
        if (Out == nullptr || OutSize <= 0)
        {
            return;
        }

        FTCHARToUTF8 Converter(*In);
        const int32 Length = FMath::Min(Converter.Length(), OutSize - 1);
        if (Length > 0)
        {
            FMemory::Memcpy(Out, Converter.Get(), static_cast<SIZE_T>(Length));
        }

        Out[Length] = '\0';
    }

    FString CleanMapName(const FString& Raw)
    {
        if (!Raw.StartsWith(TEXT("UEDPIE_")))
        {
            return Raw;
        }

        FString Trimmed = Raw.RightChop(7);
        int32 Underscore = INDEX_NONE;
        if (Trimmed.FindChar(TEXT('_'), Underscore))
        {
            Trimmed = Trimmed.RightChop(Underscore + 1);
        }

        return Trimmed;
    }
}

FGameTesterBridge::FGameTesterBridge()
    : Writer(JsonBuffer, sizeof(JsonBuffer))
{
}

FGameTesterBridge::~FGameTesterBridge()
{
    Shutdown();
}

void FGameTesterBridge::Start(UWorld* InWorld, const UGameTesterTelemetrySettings& InSettings)
{
    if (bRunning)
    {
        return;
    }

    World = InWorld;
    Host = InSettings.ResolveHost();
    UdpPort = InSettings.UdpPort;
    TcpPort = InSettings.TcpPort;
    StateHz = FMath::Clamp(
        InSettings.StateHz > 0.0f ? FMath::RoundToInt(InSettings.StateHz) : 30,
        1,
        60);
    StateInterval = 1.0f / static_cast<float>(StateHz);
    bSendPerf = InSettings.bSendPerf;
    bEnableInputEcho = InSettings.bEnableInputEcho;
    Variant = InSettings.Variant.IsEmpty() ? TEXT("B") : InSettings.Variant;
    GameVersion = InSettings.GameVersion;
    Seed = InSettings.Seed;

    EngineVersionString = FEngineVersion::Current().ToString(EVersionComponent::Patch);
    BuildIdString = FApp::GetBuildVersion();
    DeviceString = FPlatformProperties::PlatformName();

    StartSeconds = FPlatformTime::Seconds();
    StateAccumulator = 0.0f;
    PerfAccumulator = 0.0f;
    bHelloSent = false;
    bCapabilitiesSent = false;

    StateSender = new FGameTesterUdpSender(Host, UdpPort);
    ReliableSender = new FGameTesterTcpSender(Host, TcpPort);
    WakeEvent = FPlatformProcess::GetSynchEventFromPool(false);

    bRunning = true;
    bRunThread = true;
    Thread = FRunnableThread::Create(this, TEXT("GameTesterTelemetry"), 0, TPri_BelowNormal);
    TickerHandle = FTSTicker::GetCoreTicker().AddTicker(
        FTickerDelegate::CreateRaw(this, &FGameTesterBridge::Tick),
        0.0f);
}

void FGameTesterBridge::Shutdown()
{
    if (TickerHandle.IsValid())
    {
        FTSTicker::GetCoreTicker().RemoveTicker(TickerHandle);
        TickerHandle.Reset();
    }

    if (!bRunning && Thread == nullptr)
    {
        return;
    }

    if (bRunning)
    {
        Writer.Reset();
        GameTesterCore::WriteBye(Writer, NowMs());
        if (!Writer.Overflowed() && Writer.Length() > 0)
        {
            FFrame* Frame = AcquireFrame();
            if (Frame != nullptr)
            {
                FMemory::Memcpy(Frame->Bytes.GetData(), Writer.Data(), static_cast<SIZE_T>(Writer.Length()));
                Frame->Length = Writer.Length();
                Enqueue(Frame, true);
            }
        }
    }

    bRunning = false;
    FPlatformProcess::Sleep(0.05f);

    bRunThread = false;
    if (WakeEvent != nullptr)
    {
        WakeEvent->Trigger();
    }

    if (Thread != nullptr)
    {
        Thread->WaitForCompletion();
        delete Thread;
        Thread = nullptr;
    }

    delete StateSender;
    StateSender = nullptr;
    delete ReliableSender;
    ReliableSender = nullptr;

    if (WakeEvent != nullptr)
    {
        FPlatformProcess::ReturnSynchEventToPool(WakeEvent);
        WakeEvent = nullptr;
    }

    {
        FScopeLock Lock(&PoolLock);
        for (FFrame* Frame : FramePool)
        {
            delete Frame;
        }

        FramePool.Reset();
    }

    FFrame* Leftover = nullptr;
    while (StateQueue.Dequeue(Leftover))
    {
        delete Leftover;
    }

    while (ReliableQueue.Dequeue(Leftover))
    {
        delete Leftover;
    }

    StatePending.Reset();
    ReliablePending.Reset();
}

void FGameTesterBridge::SetProvider(UObject* InProvider)
{
    if (InProvider != nullptr
        && !InProvider->GetClass()->ImplementsInterface(UGameTesterTelemetryProvider::StaticClass()))
    {
        return;
    }

    Provider = InProvider;
}

bool FGameTesterBridge::Tick(float DeltaSeconds)
{
    if (!bRunning)
    {
        return false;
    }

    if (!bHelloSent)
    {
        PublishHello();
        bHelloSent = true;
    }

    if (!bCapabilitiesSent)
    {
        PublishCapabilities();
        bCapabilitiesSent = true;
    }

    StateAccumulator += DeltaSeconds;
    if (StateAccumulator >= StateInterval)
    {
        StateAccumulator = 0.0f;
        PublishState();
    }

    if (bSendPerf)
    {
        PerfAccumulator += DeltaSeconds;
        if (PerfAccumulator >= 1.0f)
        {
            PerfAccumulator = 0.0f;
            PublishPerf();
        }
    }

    return true;
}

void FGameTesterBridge::PublishHello()
{
    char EngineBuffer[64] = {};
    char BuildBuffer[64] = {};
    char GameBuffer[64] = {};
    char VariantBuffer[16] = {};
    char DeviceBuffer[64] = {};

    ToUtf8(EngineVersionString, EngineBuffer, sizeof(EngineBuffer));
    ToUtf8(BuildIdString, BuildBuffer, sizeof(BuildBuffer));
    ToUtf8(GameVersion, GameBuffer, sizeof(GameBuffer));
    ToUtf8(Variant, VariantBuffer, sizeof(VariantBuffer));
    ToUtf8(DeviceString, DeviceBuffer, sizeof(DeviceBuffer));

    const FDateTime UtcNow = FDateTime::UtcNow();

    GameTesterCore::HelloInfo Hello;
    Hello.EngineVersion = EngineBuffer;
    Hello.BuildId = BuildBuffer;
    Hello.GameVersion = GameBuffer;
    Hello.Variant = VariantBuffer;
    Hello.Seed = Seed;
    Hello.UptimeMs = NowMs();
    Hello.UtcMs = static_cast<int64>(UtcNow.ToUnixTimestamp()) * 1000 + UtcNow.GetMillisecond();
    Hello.Abi = "unknown";
    Hello.ApiLevel = 0;
    Hello.Device = DeviceBuffer;

    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    GameTesterCore::WriteHello(Writer, Hello);
    EndMessage(Frame, true);
}

void FGameTesterBridge::PublishCapabilities()
{
    CapabilitySnapshot = FGameTesterCapabilities();

    if (UObject* Object = Provider.Get())
    {
        IGameTesterTelemetryProvider::Execute_FillTelemetryCapabilities(Object, CapabilitySnapshot);
    }

    FVector2D ViewportSize = FVector2D::ZeroVector;
    if (GEngine != nullptr && GEngine->GameViewport != nullptr)
    {
        GEngine->GameViewport->GetViewportSize(ViewportSize);
    }

    const int32 Width = CapabilitySnapshot.DisplayWidth > 0
        ? CapabilitySnapshot.DisplayWidth
        : FMath::RoundToInt(ViewportSize.X);
    const int32 Height = CapabilitySnapshot.DisplayHeight > 0
        ? CapabilitySnapshot.DisplayHeight
        : FMath::RoundToInt(ViewportSize.Y);

    if (!bEnableInputEcho)
    {
        CapabilitySnapshot.bInputEcho = false;
    }

    GameTesterCore::Capabilities Caps;
    Caps.bEntities = CapabilitySnapshot.bEntities;
    Caps.bEntityVelocity = CapabilitySnapshot.bEntityVelocity;
    Caps.bEntityHitbox = CapabilitySnapshot.bEntityHitbox;
    Caps.bUiAffordances = CapabilitySnapshot.bUiAffordances;
    Caps.bFrameTiming = CapabilitySnapshot.bFrameTiming;
    Caps.bInputEcho = CapabilitySnapshot.bInputEcho;
    Caps.bMarks = CapabilitySnapshot.bMarks;
    Caps.bRngSeed = CapabilitySnapshot.bRngSeed;
    Caps.MaxEntities = FMath::Clamp(CapabilitySnapshot.MaxEntities, 0, static_cast<int32>(GameTesterCore::kMaxEntities));
    Caps.StateHz = StateHz;
    Caps.DisplayWidth = Width;
    Caps.DisplayHeight = Height;

    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    GameTesterCore::WriteCapabilities(Writer, Caps);
    EndMessage(Frame, true);
}

void FGameTesterBridge::PublishState()
{
    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    FillCoreState();
    GameTesterCore::WriteState(Writer, CoreState, NowMs());
    EndMessage(Frame, false);
}

void FGameTesterBridge::FillCoreState()
{
    Snapshot.Reset();
    if (UObject* Object = Provider.Get())
    {
        IGameTesterTelemetryProvider::Execute_FillTelemetryState(Object, Snapshot);
    }

    FString Scene = Snapshot.Scene;
    if (Scene.IsEmpty() && World.IsValid())
    {
        Scene = CleanMapName(World->GetMapName());
    }

    if (Scene.IsEmpty())
    {
        Scene = TEXT("unknown");
    }

    const FString Screen = Snapshot.Screen.IsEmpty() ? Scene : Snapshot.Screen;

    ToUtf8(Scene, SceneBuffer, sizeof(SceneBuffer));
    ToUtf8(Screen, ScreenBuffer, sizeof(ScreenBuffer));
    ToUtf8(Snapshot.State, StateBuffer, sizeof(StateBuffer));

    CoreState.Reset();
    CoreState.Scene = SceneBuffer;
    CoreState.State = StateBuffer[0] != '\0' ? StateBuffer : nullptr;
    CoreState.Screen = ScreenBuffer;

    CoreState.Player.Position = GameTesterCore::Vec2{Snapshot.Player.Position.X, Snapshot.Player.Position.Y};
    CoreState.Player.Velocity = GameTesterCore::Vec2{Snapshot.Player.Velocity.X, Snapshot.Player.Velocity.Y};
    CoreState.Player.bHasVelocity = Snapshot.Player.bHasVelocity;
    CoreState.Player.Hp = Snapshot.Player.Hp;
    CoreState.Player.Gold = Snapshot.Player.Gold;
    CoreState.Player.bHasGold = Snapshot.Player.bHasGold;

    const int32 EntityCount = FMath::Min(
        Snapshot.Entities.Num(),
        static_cast<int32>(GameTesterCore::kMaxEntities));

    for (int32 Index = 0; Index < EntityCount; ++Index)
    {
        const FGameTesterEntityState& Source = Snapshot.Entities[Index];
        ToUtf8(Source.Type, EntityTypeBuffer[Index], sizeof(EntityTypeBuffer[Index]));
        ToUtf8(Source.State, EntityStateBuffer[Index], sizeof(EntityStateBuffer[Index]));

        GameTesterCore::EntityState& Target = CoreState.Entities[Index];
        Target.Id = Source.Id;
        Target.Type = EntityTypeBuffer[Index];
        Target.Position = GameTesterCore::Vec2{Source.Position.X, Source.Position.Y};
        Target.Velocity = GameTesterCore::Vec2{Source.Velocity.X, Source.Velocity.Y};
        Target.bHasVelocity = Source.bHasVelocity;
        Target.HitRadius = Source.HitRadius;
        Target.TtlMs = Source.TtlMs;
        Target.bHasTtl = Source.bHasTtl;
        Target.State = EntityStateBuffer[Index][0] != '\0' ? EntityStateBuffer[Index] : nullptr;
    }

    CoreState.EntityCount = EntityCount;

    const int32 AffordanceCount = FMath::Min(
        Snapshot.Affordances.Num(),
        static_cast<int32>(GameTesterCore::kMaxAffordances));

    for (int32 Index = 0; Index < AffordanceCount; ++Index)
    {
        const FGameTesterUiAffordance& Source = Snapshot.Affordances[Index];
        ToUtf8(Source.Id, AffordanceIdBuffer[Index], sizeof(AffordanceIdBuffer[Index]));
        ToUtf8(Source.Label, AffordanceLabelBuffer[Index], sizeof(AffordanceLabelBuffer[Index]));

        GameTesterCore::UiAffordance& Target = CoreState.Affordances[Index];
        Target.Id = AffordanceIdBuffer[Index];
        Target.Label = AffordanceLabelBuffer[Index][0] != '\0' ? AffordanceLabelBuffer[Index] : nullptr;
        Target.X = Source.Bounds.X;
        Target.Y = Source.Bounds.Y;
        Target.Width = Source.Bounds.Z;
        Target.Height = Source.Bounds.W;
        Target.bEnabled = Source.bEnabled;
    }

    CoreState.AffordanceCount = AffordanceCount;
}

void FGameTesterBridge::PublishPerf()
{
    const double DeltaSeconds = FApp::GetDeltaTime();

    GameTesterCore::PerfSample Perf;
    Perf.FrameMs = DeltaSeconds * 1000.0;
    Perf.Fps = DeltaSeconds > 0.0 ? 1.0 / DeltaSeconds : 0.0;
    Perf.MemMb = static_cast<double>(FPlatformMemory::GetStats().UsedPhysical) / (1024.0 * 1024.0);

    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    GameTesterCore::WritePerf(Writer, Perf, NowMs());
    EndMessage(Frame, false);
}

int64 FGameTesterBridge::NowMs() const
{
    return static_cast<int64>((FPlatformTime::Seconds() - StartSeconds) * 1000.0);
}

FGameTesterBridge::FFrame* FGameTesterBridge::BeginMessage()
{
    if (!bRunning)
    {
        return nullptr;
    }

    Writer.Reset();
    return AcquireFrame();
}

void FGameTesterBridge::EndMessage(FFrame* Frame, bool bReliable)
{
    if (Frame == nullptr)
    {
        return;
    }

    if (Writer.Overflowed() || Writer.Length() <= 0)
    {
        ReleaseFrame(Frame);
        return;
    }

    FMemory::Memcpy(Frame->Bytes.GetData(), Writer.Data(), static_cast<SIZE_T>(Writer.Length()));
    Frame->Length = Writer.Length();
    Enqueue(Frame, bReliable);
}

FGameTesterBridge::FFrame* FGameTesterBridge::AcquireFrame()
{
    {
        FScopeLock Lock(&PoolLock);
        if (FramePool.Num() > 0)
        {
            FFrame* Pooled = FramePool.Last();
            FramePool.RemoveAt(FramePool.Num() - 1);
            return Pooled;
        }
    }

    FFrame* Frame = new FFrame();
    Frame->Bytes.SetNumUninitialized(16384);
    return Frame;
}

void FGameTesterBridge::ReleaseFrame(FFrame* Frame)
{
    if (Frame == nullptr)
    {
        return;
    }

    Frame->Length = 0;
    FScopeLock Lock(&PoolLock);
    FramePool.Add(Frame);
}

bool FGameTesterBridge::Enqueue(FFrame* Frame, bool bReliable)
{
    if (Frame == nullptr)
    {
        return false;
    }

    if (bReliable)
    {
        if (ReliablePending.GetValue() >= 64)
        {
            ReleaseFrame(Frame);
            return false;
        }

        ReliablePending.Increment();
        ReliableQueue.Enqueue(Frame);
    }
    else
    {
        if (StatePending.GetValue() >= 256)
        {
            ReleaseFrame(Frame);
            return false;
        }

        StatePending.Increment();
        StateQueue.Enqueue(Frame);
    }

    if (WakeEvent != nullptr)
    {
        WakeEvent->Trigger();
    }

    return true;
}

bool FGameTesterBridge::DrainQueue(
    TQueue<FFrame*, EQueueMode::Spsc>& Queue,
    FThreadSafeCounter& Pending,
    FGameTesterSender* Sender)
{
    bool bWorked = false;
    FFrame* Frame = nullptr;

    while (Queue.Dequeue(Frame))
    {
        bWorked = true;
        Pending.Decrement();

        if (Sender != nullptr && Frame->Length > 0)
        {
            Sender->Send(Frame->Bytes.GetData(), Frame->Length);
        }

        ReleaseFrame(Frame);
        Frame = nullptr;
    }

    return bWorked;
}

uint32 FGameTesterBridge::Run()
{
    while (bRunThread)
    {
        bool bWorked = DrainQueue(StateQueue, StatePending, StateSender);
        bWorked |= DrainQueue(ReliableQueue, ReliablePending, ReliableSender);

        if (!bWorked && WakeEvent != nullptr)
        {
            WakeEvent->Wait(50);
        }
    }

    DrainQueue(StateQueue, StatePending, StateSender);
    DrainQueue(ReliableQueue, ReliablePending, ReliableSender);
    return 0;
}

void FGameTesterBridge::Stop()
{
    bRunThread = false;
    if (WakeEvent != nullptr)
    {
        WakeEvent->Trigger();
    }
}

void FGameTesterBridge::Mark(const FString& Label, const FString& Note)
{
    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    char LabelBuffer[128] = {};
    char NoteBuffer[512] = {};
    ToUtf8(Label, LabelBuffer, sizeof(LabelBuffer));
    ToUtf8(Note, NoteBuffer, sizeof(NoteBuffer));

    GameTesterCore::WriteMark(Writer, LabelBuffer, NoteBuffer, NowMs());
    EndMessage(Frame, true);
}

void FGameTesterBridge::Event(const FString& EventName, const FString& Level, float DurationMs)
{
    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    char EventBuffer[64] = {};
    char LevelBuffer[64] = {};
    ToUtf8(EventName, EventBuffer, sizeof(EventBuffer));
    ToUtf8(Level, LevelBuffer, sizeof(LevelBuffer));

    GameTesterCore::WriteEvent(Writer, EventBuffer, LevelBuffer, DurationMs, NowMs());
    EndMessage(Frame, true);
}

void FGameTesterBridge::TelemetryAssert(
    const FString& Id,
    bool bOk,
    const FString& Message,
    const FString& Severity)
{
    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    char IdBuffer[128] = {};
    char MessageBuffer[512] = {};
    char SeverityBuffer[32] = {};
    ToUtf8(Id, IdBuffer, sizeof(IdBuffer));
    ToUtf8(Message, MessageBuffer, sizeof(MessageBuffer));
    ToUtf8(Severity, SeverityBuffer, sizeof(SeverityBuffer));

    GameTesterCore::WriteAssert(Writer, IdBuffer, bOk, MessageBuffer, SeverityBuffer, NowMs());
    EndMessage(Frame, true);
}

void FGameTesterBridge::EchoTouch(
    int32 PointerId,
    const FString& Action,
    const FVector2D& Position,
    double TimeMs)
{
    if (!bEnableInputEcho)
    {
        return;
    }

    FFrame* Frame = BeginMessage();
    if (Frame == nullptr)
    {
        return;
    }

    char ActionBuffer[16] = {};
    ToUtf8(Action, ActionBuffer, sizeof(ActionBuffer));

    GameTesterCore::TouchEcho Echo;
    Echo.Pointer = PointerId;
    Echo.X = Position.X;
    Echo.Y = Position.Y;
    Echo.EventTimeMs = TimeMs >= 0.0 ? static_cast<int64>(TimeMs) : NowMs();

    GameTesterCore::WriteInputEcho(Writer, ActionBuffer, Echo);
    EndMessage(Frame, true);
}



