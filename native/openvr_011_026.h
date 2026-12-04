#pragma once
#include "openvr.h"

// Valve OpenVR v2.15.6 declarations; public SDK, copyright Valve Corporation.
// Common payloads use the pinned SDK types after signature/layout comparison.
namespace fgs_latest {
using namespace vr;
struct InputBindingInfo {
    char device_path[128], input_path[128], mode[128], slot[128], source_type[32];
};
struct EyeTrackingData {
    bool active, valid, tracked;
    HmdVector3_t origin, target;
};
enum class DistortionChannel : uint32_t { Red, Green, Blue, InverseRed, InverseGreen, InverseBlue, Count };
struct DistortionCoordinate { float u, v; };
static_assert(sizeof(InputBindingInfo) == 544 && alignof(InputBindingInfo) == 1, "Input011 binding ABI");
static_assert(sizeof(EyeTrackingData) == 28 && alignof(EyeTrackingData) == 4, "Input011 eye ABI");
class Input {
public:
    virtual EVRInputError SetActionManifestPath(const char *) = 0;
    virtual EVRInputError GetActionSetHandle(const char *, VRActionSetHandle_t *) = 0;
    virtual EVRInputError GetActionHandle(const char *, VRActionHandle_t *) = 0;
    virtual EVRInputError GetInputSourceHandle(const char *, VRInputValueHandle_t *) = 0;
    virtual EVRInputError UpdateActionState(VRActiveActionSet_t *, uint32_t, uint32_t) = 0;
    virtual EVRInputError GetDigitalActionData(VRActionHandle_t, InputDigitalActionData_t *, uint32_t, VRInputValueHandle_t) = 0;
    virtual EVRInputError GetAnalogActionData(VRActionHandle_t, InputAnalogActionData_t *, uint32_t, VRInputValueHandle_t) = 0;
    virtual EVRInputError GetPoseActionDataRelativeToNow(VRActionHandle_t, ETrackingUniverseOrigin, float, InputPoseActionData_t *, uint32_t, VRInputValueHandle_t) = 0;
    virtual EVRInputError GetPoseActionDataForNextFrame(VRActionHandle_t, ETrackingUniverseOrigin, InputPoseActionData_t *, uint32_t, VRInputValueHandle_t) = 0;
    virtual EVRInputError GetSkeletalActionData(VRActionHandle_t, InputSkeletalActionData_t *, uint32_t) = 0;
    virtual EVRInputError GetDominantHand(ETrackedControllerRole *) = 0;
    virtual EVRInputError SetDominantHand(ETrackedControllerRole) = 0;
    virtual EVRInputError GetEyeTrackingDataRelativeToNow(VRActionHandle_t, ETrackingUniverseOrigin, float, EyeTrackingData *, uint32_t) = 0;
    virtual EVRInputError GetEyeTrackingDataForNextFrame(VRActionHandle_t, ETrackingUniverseOrigin, EyeTrackingData *, uint32_t) = 0;
    virtual EVRInputError GetBoneCount(VRActionHandle_t, uint32_t *) = 0;
    virtual EVRInputError GetBoneHierarchy(VRActionHandle_t, BoneIndex_t *, uint32_t) = 0;
    virtual EVRInputError GetBoneName(VRActionHandle_t, BoneIndex_t, char *, uint32_t) = 0;
    virtual EVRInputError GetSkeletalReferenceTransforms(VRActionHandle_t, EVRSkeletalTransformSpace, EVRSkeletalReferencePose, VRBoneTransform_t *, uint32_t) = 0;
    virtual EVRInputError GetSkeletalTrackingLevel(VRActionHandle_t, EVRSkeletalTrackingLevel *) = 0;
    virtual EVRInputError GetSkeletalBoneData(VRActionHandle_t, EVRSkeletalTransformSpace, EVRSkeletalMotionRange, VRBoneTransform_t *, uint32_t) = 0;
    virtual EVRInputError GetSkeletalSummaryData(VRActionHandle_t, EVRSummaryType, VRSkeletalSummaryData_t *) = 0;
    virtual EVRInputError GetSkeletalBoneDataCompressed(VRActionHandle_t, EVRSkeletalMotionRange, void *, uint32_t, uint32_t *) = 0;
    virtual EVRInputError DecompressSkeletalBoneData(const void *, uint32_t, EVRSkeletalTransformSpace, VRBoneTransform_t *, uint32_t) = 0;
    virtual EVRInputError TriggerHapticVibrationAction(VRActionHandle_t, float, float, float, float, VRInputValueHandle_t) = 0;
    virtual EVRInputError GetActionOrigins(VRActionSetHandle_t, VRActionHandle_t, VRInputValueHandle_t *, uint32_t) = 0;
    virtual EVRInputError GetOriginLocalizedName(VRInputValueHandle_t, char *, uint32_t, int32_t) = 0;
    virtual EVRInputError GetOriginTrackedDeviceInfo(VRInputValueHandle_t, InputOriginInfo_t *, uint32_t) = 0;
    virtual EVRInputError GetActionBindingInfo(VRActionHandle_t, InputBindingInfo *, uint32_t, uint32_t, uint32_t *) = 0;
    virtual EVRInputError ShowActionOrigins(VRActionSetHandle_t, VRActionHandle_t) = 0;
    virtual EVRInputError ShowBindingsForActionSet(VRActiveActionSet_t *, uint32_t, uint32_t, VRInputValueHandle_t) = 0;
    virtual EVRInputError GetComponentStateForBinding(const char *, const char *, const InputBindingInfo *, uint32_t, uint32_t, RenderModel_ComponentState_t *) = 0;
    virtual bool IsUsingLegacyInput() = 0;
    virtual EVRInputError OpenBindingUI(const char *, VRActionSetHandle_t, VRInputValueHandle_t, bool) = 0;
    virtual EVRInputError GetBindingVariant(VRInputValueHandle_t, char *, uint32_t) = 0;
};
class System {
public:
    virtual void GetRecommendedRenderTargetSize(uint32_t *, uint32_t *) = 0;
    virtual HmdMatrix44_t GetProjectionMatrix(EVREye, float, float) = 0;
    virtual void GetProjectionRaw(EVREye, float *, float *, float *, float *) = 0;
    virtual bool ComputeDistortion(EVREye, float, float, DistortionCoordinates_t *) = 0;
    virtual bool ComputeDistortionSet(EVREye, DistortionChannel, bool, uint32_t, const DistortionCoordinate *, DistortionCoordinate *) = 0;
    virtual HmdMatrix34_t GetEyeToHeadTransform(EVREye) = 0;
    virtual bool GetTimeSinceLastVsync(float *, uint64_t *) = 0;
    virtual int32_t GetD3D9AdapterIndex() = 0;
    virtual void GetDXGIOutputInfo(int32_t *) = 0;
    virtual void GetOutputDevice(uint64_t *, ETextureType, VkInstance_T *) = 0;
    virtual bool IsDisplayOnDesktop() = 0;
    virtual bool SetDisplayVisibility(bool) = 0;
    virtual void GetDeviceToAbsoluteTrackingPose(ETrackingUniverseOrigin, float, TrackedDevicePose_t *, uint32_t) = 0;
    virtual HmdMatrix34_t GetSeatedZeroPoseToStandingAbsoluteTrackingPose() = 0;
    virtual HmdMatrix34_t GetRawZeroPoseToStandingAbsoluteTrackingPose() = 0;
    virtual uint32_t GetSortedTrackedDeviceIndicesOfClass(ETrackedDeviceClass, TrackedDeviceIndex_t *, uint32_t, TrackedDeviceIndex_t) = 0;
    virtual EDeviceActivityLevel GetTrackedDeviceActivityLevel(TrackedDeviceIndex_t) = 0;
    virtual void ApplyTransform(TrackedDevicePose_t *, const TrackedDevicePose_t *, const HmdMatrix34_t *) = 0;
    virtual TrackedDeviceIndex_t GetTrackedDeviceIndexForControllerRole(ETrackedControllerRole) = 0;
    virtual ETrackedControllerRole GetControllerRoleForTrackedDeviceIndex(TrackedDeviceIndex_t) = 0;
    virtual ETrackedDeviceClass GetTrackedDeviceClass(TrackedDeviceIndex_t) = 0;
    virtual bool IsTrackedDeviceConnected(TrackedDeviceIndex_t) = 0;
    virtual bool GetBoolTrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, ETrackedPropertyError *) = 0;
    virtual float GetFloatTrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, ETrackedPropertyError *) = 0;
    virtual int32_t GetInt32TrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, ETrackedPropertyError *) = 0;
    virtual uint64_t GetUint64TrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, ETrackedPropertyError *) = 0;
    virtual HmdMatrix34_t GetMatrix34TrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, ETrackedPropertyError *) = 0;
    virtual uint32_t GetArrayTrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, PropertyTypeTag_t, void *, uint32_t, ETrackedPropertyError *) = 0;
    virtual uint32_t GetStringTrackedDeviceProperty(TrackedDeviceIndex_t, ETrackedDeviceProperty, char *, uint32_t, ETrackedPropertyError *) = 0;
    virtual const char *GetPropErrorNameFromEnum(ETrackedPropertyError) = 0;
    virtual bool PollNextEvent(VREvent_t *, uint32_t) = 0;
    virtual bool PollNextEventWithPose(ETrackingUniverseOrigin, VREvent_t *, uint32_t, TrackedDevicePose_t *) = 0;
    virtual bool PollNextEventWithPoseAndOverlays(ETrackingUniverseOrigin, VREvent_t *, uint32_t, TrackedDevicePose_t *, VROverlayHandle_t *) = 0;
    virtual const char *GetEventTypeNameFromEnum(EVREventType) = 0;
    virtual HiddenAreaMesh_t GetHiddenAreaMesh(EVREye, EHiddenAreaMeshType) = 0;
    virtual bool GetEyeTrackedFoveationCenter(HmdVector2_t *, HmdVector2_t *) = 0;
    virtual bool GetEyeTrackedFoveationCenterForProjection(const HmdMatrix44_t *, HmdVector2_t *) = 0;
    virtual bool GetControllerState(TrackedDeviceIndex_t, VRControllerState_t *, uint32_t) = 0;
    virtual bool GetControllerStateWithPose(ETrackingUniverseOrigin, TrackedDeviceIndex_t, VRControllerState_t *, uint32_t, TrackedDevicePose_t *) = 0;
    virtual void TriggerHapticPulse(TrackedDeviceIndex_t, uint32_t, unsigned short) = 0;
    virtual const char *GetButtonIdNameFromEnum(EVRButtonId) = 0;
    virtual const char *GetControllerAxisTypeNameFromEnum(EVRControllerAxisType) = 0;
    virtual bool IsInputAvailable() = 0;
    virtual bool IsSteamVRDrawingControllers() = 0;
    virtual bool ShouldApplicationPause() = 0;
    virtual bool ShouldApplicationReduceRenderingWork() = 0;
    virtual EVRFirmwareError PerformFirmwareUpdate(TrackedDeviceIndex_t) = 0;
    virtual void AcknowledgeQuit_Exiting() = 0;
    virtual uint32_t GetAppContainerFilePaths(char *, uint32_t) = 0;
    virtual const char *GetRuntimeVersion() = 0;
    virtual EVRInitError SetSDKVersion(uint32_t, uint32_t, uint32_t) = 0;
};
} // namespace fgs_latest
