#include "GameTesterConformance.h"

#include "GameTesterTelemetrySubsystem.h"

#include "Engine/Canvas.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "HAL/PlatformTime.h"

namespace
{
    UGameTesterTelemetrySubsystem* GetTelemetry(AActor* Actor)
    {
        if (Actor == nullptr)
        {
            return nullptr;
        }

        if (UGameInstance* GameInstance = Actor->GetGameInstance())
        {
            return GameInstance->GetSubsystem<UGameTesterTelemetrySubsystem>();
        }

        return nullptr;
    }
}

// -- controller ---------------------------------------------------------------------------

AGameTesterConformanceController::AGameTesterConformanceController()
{
    PrimaryActorTick.bCanEverTick = false;
}

void AGameTesterConformanceController::InputTouch(
    uint32 Handle,
    ETouchType::Type Type,
    const FVector2D& TouchLocation,
    float Force,
    FDateTime DeviceTimestamp)
{
    Super::InputTouch(Handle, Type, TouchLocation, Force, DeviceTimestamp);

    UGameTesterTelemetrySubsystem* Telemetry = GetTelemetry(this);
    if (Telemetry == nullptr)
    {
        return;
    }

    EGameTesterTouchPhase Phase = EGameTesterTouchPhase::Move;
    switch (Type)
    {
    case ETouchType::Began:
        Phase = EGameTesterTouchPhase::Down;
        ++TapCount;
        Telemetry->Mark(TEXT("tap_received"), FString::FromInt(TapCount));
        break;
    case ETouchType::FirstMove:
    case ETouchType::Moved:
        Phase = EGameTesterTouchPhase::Move;
        break;
    case ETouchType::Ended:
        Phase = EGameTesterTouchPhase::Up;
        break;
    default:
        return;
    }

    // Observation time on the game's monotonic clock; the host's ClockModel absorbs the offset.
    Telemetry->EchoTouch(
        static_cast<int32>(Handle),
        Phase,
        TouchLocation,
        FPlatformTime::Seconds() * 1000.0);
}

// -- HUD ----------------------------------------------------------------------------------

AGameTesterConformanceHUD::AGameTesterConformanceHUD()
{
    PrimaryActorTick.bCanEverTick = true;
}

void AGameTesterConformanceHUD::BeginPlay()
{
    Super::BeginPlay();

    SimStartSeconds = GetWorld() != nullptr ? GetWorld()->GetTimeSeconds() : 0.0f;
    RefreshViewportSize();

    if (UGameTesterTelemetrySubsystem* Telemetry = GetTelemetry(this))
    {
        Telemetry->RegisterProvider(this);
    }
}

void AGameTesterConformanceHUD::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
    if (UGameTesterTelemetrySubsystem* Telemetry = GetTelemetry(this))
    {
        Telemetry->UnregisterProvider(this);
    }

    Super::EndPlay(EndPlayReason);
}

void AGameTesterConformanceHUD::RefreshViewportSize()
{
    if (GEngine != nullptr && GEngine->GameViewport != nullptr)
    {
        FVector2D Size = FVector2D::ZeroVector;
        GEngine->GameViewport->GetViewportSize(Size);
        if (Size.X > 0.0 && Size.Y > 0.0)
        {
            ScreenWidth = FMath::RoundToInt(Size.X);
            ScreenHeight = FMath::RoundToInt(Size.Y);
        }
    }
}

int32 AGameTesterConformanceHUD::GetTapCount() const
{
    if (const AGameTesterConformanceController* Controller =
            Cast<AGameTesterConformanceController>(PlayerOwner))
    {
        return Controller->TapCount;
    }

    return 0;
}

void AGameTesterConformanceHUD::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);

    UWorld* World = GetWorld();
    if (World == nullptr)
    {
        return;
    }

    const float Time = World->GetTimeSeconds() - SimStartSeconds;
    const float Width = static_cast<float>(ScreenWidth);
    const float Height = static_cast<float>(ScreenHeight);

    const float Span = FMath::Max(1.0f, Width - 2.0f * MarginPx);
    const float Phase = FMath::Fmod(Time * TargetSpeedPx, 2.0f * Span);
    const bool bForward = Phase <= Span;
    TargetX = MarginPx + (bForward ? Phase : 2.0f * Span - Phase);
    TargetVx = bForward ? TargetSpeedPx : -TargetSpeedPx;

    const float Angle = FMath::DegreesToRadians(OrbitDegreesPerSecond * Time);
    OrbiterX = Width * 0.5f + FMath::Cos(Angle) * OrbitRadiusPx;
    OrbiterY = Height * 0.62f + FMath::Sin(Angle) * OrbitRadiusPx;

    bFlashing = FlashPeriodSeconds > 0.0f
        && FMath::Fmod(Time, FlashPeriodSeconds) < FlashDurationSeconds;

    if (bFlashing && !bWasFlashing)
    {
        if (UGameTesterTelemetrySubsystem* Telemetry = GetTelemetry(this))
        {
            Telemetry->Mark(TEXT("flash_start"), FString::Printf(TEXT("t=%.2f"), Time));
        }
    }

    bWasFlashing = bFlashing;
}

void AGameTesterConformanceHUD::DrawHUD()
{
    Super::DrawHUD();

    if (Canvas == nullptr)
    {
        return;
    }

    ScreenWidth = Canvas->SizeX;
    ScreenHeight = Canvas->SizeY;

    const float Width = static_cast<float>(ScreenWidth);
    const float Height = static_cast<float>(ScreenHeight);

    DrawRect(FLinearColor(0.06f, 0.07f, 0.09f, 1.0f), 0.0f, 0.0f, Width, Height);
    DrawRect(
        FLinearColor(0.20f, 0.85f, 0.95f, 1.0f),
        TargetX - 14.0f,
        Height * 0.5f - 14.0f,
        28.0f,
        28.0f);
    DrawRect(
        FLinearColor(0.95f, 0.62f, 0.18f, 1.0f),
        OrbiterX - 10.0f,
        OrbiterY - 10.0f,
        20.0f,
        20.0f);

    if (bFlashing)
    {
        DrawRect(FLinearColor(1.0f, 1.0f, 1.0f, 0.85f), 0.0f, 0.0f, Width, Height);
    }

    UFont* Font = GEngine != nullptr ? GEngine->GetMediumFont() : nullptr;
    const float Time = GetWorld() != nullptr ? GetWorld()->GetTimeSeconds() - SimStartSeconds : 0.0f;

    DrawText(
        FString::Printf(TEXT("conformance t=%.2fs taps=%d"), Time, GetTapCount()),
        FLinearColor::White,
        16.0f,
        12.0f,
        Font,
        1.0f,
        false);
    DrawText(
        FString::Printf(TEXT("target x=%.0f vx=%.0f  screen=%dx%d"), TargetX, TargetVx, ScreenWidth, ScreenHeight),
        FLinearColor::White,
        16.0f,
        40.0f,
        Font,
        1.0f,
        false);
}

void AGameTesterConformanceHUD::FillTelemetryCapabilities_Implementation(
    FGameTesterCapabilities& Capabilities)
{
    Capabilities.bEntities = true;
    Capabilities.bEntityVelocity = true;
    Capabilities.bEntityHitbox = true;
    Capabilities.bUiAffordances = true;
    Capabilities.bFrameTiming = true;
    Capabilities.bInputEcho = true;
    Capabilities.bMarks = true;
    Capabilities.MaxEntities = 8;
    Capabilities.DisplayWidth = ScreenWidth;
    Capabilities.DisplayHeight = ScreenHeight;
}

void AGameTesterConformanceHUD::FillTelemetryState_Implementation(FGameTesterStateSnapshot& Snapshot)
{
    const float Width = static_cast<float>(ScreenWidth);
    const float Height = static_cast<float>(ScreenHeight);
    const float Time = GetWorld() != nullptr ? GetWorld()->GetTimeSeconds() - SimStartSeconds : 0.0f;
    const float Angle = FMath::DegreesToRadians(OrbitDegreesPerSecond * Time);
    const float Omega = FMath::DegreesToRadians(OrbitDegreesPerSecond);

    Snapshot.Scene = TEXT("conformance");
    Snapshot.State = bFlashing ? TEXT("flash") : TEXT("steady");
    Snapshot.Screen = TEXT("conformance");

    Snapshot.Player.Position = FVector2D(TargetX, Height * 0.5f);
    Snapshot.Player.Velocity = FVector2D(TargetVx, 0.0f);
    Snapshot.Player.bHasVelocity = true;
    Snapshot.Player.Hp = 100.0f;
    Snapshot.Player.Gold = GetTapCount();
    Snapshot.Player.bHasGold = true;

    FGameTesterEntityState Orbiter;
    Orbiter.Id = 2;
    Orbiter.Type = TEXT("orbiter");
    Orbiter.Position = FVector2D(OrbiterX, OrbiterY);
    Orbiter.Velocity = FVector2D(
        -FMath::Sin(Angle) * OrbitRadiusPx * Omega,
        FMath::Cos(Angle) * OrbitRadiusPx * Omega);
    Orbiter.bHasVelocity = true;
    Orbiter.HitRadius = 10.0f;
    Snapshot.Entities.Add(Orbiter);

    FGameTesterUiAffordance TapArea;
    TapArea.Id = TEXT("tap_area");
    TapArea.Label = TEXT("Tap");
    TapArea.Bounds = FVector4(Width * 0.25f, Height * 0.8f, Width * 0.5f, Height * 0.15f);
    TapArea.bEnabled = true;
    Snapshot.Affordances.Add(TapArea);
}

// -- game mode ----------------------------------------------------------------------------

AGameTesterConformanceGameMode::AGameTesterConformanceGameMode()
{
    PlayerControllerClass = AGameTesterConformanceController::StaticClass();
    HUDClass = AGameTesterConformanceHUD::StaticClass();
}
