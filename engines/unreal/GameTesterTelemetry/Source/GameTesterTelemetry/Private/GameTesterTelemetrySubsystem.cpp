#include "GameTesterTelemetrySubsystem.h"

#include "GameTesterBridge.h"
#include "GameTesterTelemetrySettings.h"

#include "Engine/GameInstance.h"
#include "Engine/World.h"

void UGameTesterTelemetrySubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
    Super::Initialize(Collection);

    const UGameTesterTelemetrySettings* Settings = GetDefault<UGameTesterTelemetrySettings>();
    if (Settings == nullptr || !Settings->bEnabled)
    {
        return;
    }

    UWorld* World = nullptr;
    if (UGameInstance* GameInstance = GetGameInstance())
    {
        World = GameInstance->GetWorld();
    }

    Bridge = MakeShared<FGameTesterBridge>();
    Bridge->Start(World, *Settings);
}

void UGameTesterTelemetrySubsystem::Deinitialize()
{
    if (Bridge.IsValid())
    {
        Bridge->Shutdown();
        Bridge.Reset();
    }

    Super::Deinitialize();
}

bool UGameTesterTelemetrySubsystem::IsTelemetryActive() const
{
    return Bridge.IsValid() && Bridge->IsRunning();
}

void UGameTesterTelemetrySubsystem::RegisterProvider(UObject* Provider)
{
    if (Bridge.IsValid())
    {
        Bridge->SetProvider(Provider);
    }
}

void UGameTesterTelemetrySubsystem::UnregisterProvider(UObject* Provider)
{
    if (Bridge.IsValid())
    {
        Bridge->SetProvider(nullptr);
    }
}

void UGameTesterTelemetrySubsystem::Mark(const FString& Label, const FString& Note)
{
    if (Bridge.IsValid())
    {
        Bridge->Mark(Label, Note);
    }
}

void UGameTesterTelemetrySubsystem::Event(const FString& EventName, const FString& Level, float DurationMs)
{
    if (Bridge.IsValid())
    {
        Bridge->Event(EventName, Level, DurationMs);
    }
}

void UGameTesterTelemetrySubsystem::TelemetryAssert(
    const FString& Id,
    bool bOk,
    const FString& Message,
    const FString& Severity)
{
    if (Bridge.IsValid())
    {
        Bridge->TelemetryAssert(Id, bOk, Message, Severity);
    }
}

void UGameTesterTelemetrySubsystem::EchoTouch(
    int32 PointerId,
    EGameTesterTouchPhase Phase,
    FVector2D ScreenPosition,
    double TimeMs)
{
    if (!Bridge.IsValid())
    {
        return;
    }

    FString Action = TEXT("DOWN");
    switch (Phase)
    {
    case EGameTesterTouchPhase::Move:
        Action = TEXT("MOVE");
        break;
    case EGameTesterTouchPhase::Up:
        Action = TEXT("UP");
        break;
    case EGameTesterTouchPhase::Cancel:
        Action = TEXT("CANCEL");
        break;
    default:
        Action = TEXT("DOWN");
        break;
    }

    Bridge->EchoTouch(PointerId, Action, ScreenPosition, TimeMs);
}
