#pragma once

#include "CoreMinimal.h"
#include "Containers/Queue.h"
#include "Containers/Ticker.h"
#include "Core/GameTesterCore.h"
#include "HAL/CriticalSection.h"
#include "HAL/Runnable.h"
#include "HAL/ThreadSafeBool.h"
#include "HAL/ThreadSafeCounter.h"

class FGameTesterSender;
class UGameTesterTelemetrySettings;
class UWorld;

/**
 * Owns the tick pump, the two bounded queues, the sender thread and the transports.
 *
 * Publishing happens on the game thread only (tick plus Blueprint-callable entry points), which is
 * what makes the single-producer queues safe. The sender thread never touches UObjects.
 */
class FGameTesterBridge : public FRunnable
{
public:
    FGameTesterBridge();
    virtual ~FGameTesterBridge() override;

    void Start(UWorld* InWorld, const UGameTesterTelemetrySettings& InSettings);
    void Shutdown();

    void SetProvider(UObject* InProvider);
    bool IsRunning() const { return bRunning; }

    void Mark(const FString& Label, const FString& Note);
    void Event(const FString& EventName, const FString& Level, float DurationMs);
    void TelemetryAssert(const FString& Id, bool bOk, const FString& Message, const FString& Severity);
    void EchoTouch(int32 PointerId, const FString& Action, const FVector2D& Position, double TimeMs);

    // FRunnable
    virtual uint32 Run() override;
    virtual void Stop() override;

private:
    struct FFrame
    {
        TArray<uint8> Bytes;
        int32 Length = 0;
    };

    bool Tick(float DeltaSeconds);
    void PublishHello();
    void PublishCapabilities();
    void PublishState();
    void PublishPerf();

    FFrame* BeginMessage();
    void EndMessage(FFrame* Frame, bool bReliable);

    FFrame* AcquireFrame();
    void ReleaseFrame(FFrame* Frame);
    bool Enqueue(FFrame* Frame, bool bReliable);
    bool DrainQueue(TQueue<FFrame*, EQueueMode::Spsc>& Queue, FThreadSafeCounter& Pending, FGameTesterSender* Sender);

    void FillCoreState();
    int64 NowMs() const;

    // configuration
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<UObject> Provider;

    FString Host = TEXT("127.0.0.1");
    int32 UdpPort = 9871;
    int32 TcpPort = 9872;
    int32 StateHz = 30;
    float StateInterval = 1.0f / 30.0f;
    bool bSendPerf = true;
    bool bEnableInputEcho = true;
    FString Variant = TEXT("B");
    FString GameVersion = TEXT("0.0.0");
    int32 Seed = 0;

    FString EngineVersionString;
    FString BuildIdString;
    FString DeviceString;

    // runtime
    FThreadSafeBool bRunning;
    FThreadSafeBool bRunThread;
    bool bHelloSent = false;
    bool bCapabilitiesSent = false;
    float StateAccumulator = 0.0f;
    float PerfAccumulator = 0.0f;
    double StartSeconds = 0.0;
    FTSTicker::FDelegateHandle TickerHandle;

    FRunnableThread* Thread = nullptr;
    FEvent* WakeEvent = nullptr;
    FGameTesterSender* StateSender = nullptr;
    FGameTesterSender* ReliableSender = nullptr;

    TQueue<FFrame*, EQueueMode::Spsc> StateQueue;
    TQueue<FFrame*, EQueueMode::Spsc> ReliableQueue;
    FThreadSafeCounter StatePending;
    FThreadSafeCounter ReliablePending;

    FCriticalSection PoolLock;
    TArray<FFrame*> FramePool;

    // serialization buffers: stable for the lifetime of the bridge
    char JsonBuffer[16384] = {};
    GameTesterCore::JsonWriter Writer;

    FGameTesterStateSnapshot Snapshot;
    FGameTesterCapabilities CapabilitySnapshot;

    char SceneBuffer[128] = {};
    char StateBuffer[64] = {};
    char ScreenBuffer[128] = {};
    char EntityTypeBuffer[GameTesterCore::kMaxEntities][64] = {};
    char EntityStateBuffer[GameTesterCore::kMaxEntities][64] = {};
    char AffordanceIdBuffer[GameTesterCore::kMaxAffordances][64] = {};
    char AffordanceLabelBuffer[GameTesterCore::kMaxAffordances][64] = {};

    GameTesterCore::StateSnapshot CoreState;
};
