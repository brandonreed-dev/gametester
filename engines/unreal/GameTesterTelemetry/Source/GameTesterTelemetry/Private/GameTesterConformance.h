#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "GameFramework/PlayerController.h"
#include "GameTesterTelemetryTypes.h"
#include "InputCoreTypes.h"
#include "GameTesterConformance.generated.h"

/**
 * Forwards real touches to telemetry with a fixed observation timestamp, and counts taps so the
 * HUD can report them as ground truth.
 */
UCLASS()
class GAMETESTERTELEMETRY_API AGameTesterConformanceController : public APlayerController
{
    GENERATED_BODY()

public:
    AGameTesterConformanceController();

    virtual void InputTouch(
        uint32 Handle,
        ETouchType::Type Type,
        const FVector2D& TouchLocation,
        float Force,
        FDateTime DeviceTimestamp) override;

    UPROPERTY(BlueprintReadOnly, Category = "GameTester")
    int32 TapCount = 0;
};

/**
 * Known-signal scene drawn with AHUD::DrawRect, so positions are exactly screen pixels:
 * a cyan target on a triangle wave, an orange orbiter, a periodic white flash, and tap marks.
 */
UCLASS()
class GAMETESTERTELEMETRY_API AGameTesterConformanceHUD : public AHUD, public IGameTesterTelemetryProvider
{
    GENERATED_BODY()

public:
    AGameTesterConformanceHUD();

    virtual void BeginPlay() override;
    virtual void EndPlay(const EEndPlayReason::Type EndPlayReason) override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void DrawHUD() override;

    virtual void FillTelemetryCapabilities_Implementation(FGameTesterCapabilities& Capabilities) override;
    virtual void FillTelemetryState_Implementation(FGameTesterStateSnapshot& Snapshot) override;

    UPROPERTY(EditAnywhere, Category = "Conformance")
    float TargetSpeedPx = 320.0f;

    UPROPERTY(EditAnywhere, Category = "Conformance")
    float MarginPx = 120.0f;

    UPROPERTY(EditAnywhere, Category = "Conformance")
    float OrbitRadiusPx = 220.0f;

    UPROPERTY(EditAnywhere, Category = "Conformance")
    float OrbitDegreesPerSecond = 90.0f;

    UPROPERTY(EditAnywhere, Category = "Conformance")
    float FlashPeriodSeconds = 3.0f;

    UPROPERTY(EditAnywhere, Category = "Conformance")
    float FlashDurationSeconds = 0.12f;

private:
    int32 GetTapCount() const;
    void RefreshViewportSize();

    float SimStartSeconds = 0.0f;
    float TargetX = 0.0f;
    float TargetVx = 0.0f;
    float OrbiterX = 0.0f;
    float OrbiterY = 0.0f;
    bool bFlashing = false;
    bool bWasFlashing = false;
    int32 ScreenWidth = 1920;
    int32 ScreenHeight = 1080;
};

UCLASS()
class GAMETESTERTELEMETRY_API AGameTesterConformanceGameMode : public AGameModeBase
{
    GENERATED_BODY()

public:
    AGameTesterConformanceGameMode();
};
