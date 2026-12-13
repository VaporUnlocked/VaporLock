// .vl forward operators, compiled individually as cs_5_1.
// b0 contains 16 root DWORDs in the declared order. All buffer offsets are
// 32-bit word indices. The caller binds the activation arena at u0 and the
// read-only coefficient buffer at t0. Inputs and outputs use distinct ranges,
// and the caller inserts a UAV barrier between dependent dispatches.
//
// Activation tensors are CHW. Convolution coefficients are grouped OIHW,
// followed by a separately addressed bias vector, with 0xffffffff for absent
// bias. Concatenate uses inputChannels as the descriptor count and loads
// pairs of activation offset and exclusive cumulative channel at coefficientOffset.
// Resize maps each output coordinate by floor(position * inputExtent / outputExtent).
// An otherwise unused input1Offset (Convolution) or groups (Add) can be set to
// one to apply ReLU before writing to outputOffset. Unfused dispatches use zero.
//
// Each group has 64 threads. Convolution dispatches outputChannels times
// ceil(outputHeight * outputWidth / 64) groups. Every other entry dispatches
// ceil(outputChannels * outputHeight * outputWidth / 64) groups. Flatten
// Dispatch(x,y,1) with dispatchGroupsX = x, where x and y are each at most 65535.

cbuffer ForwardConstants : register(b0)
{
    uint input0Offset;
    uint input1Offset;
    uint outputOffset;
    uint inputChannels;

    uint inputHeight;
    uint inputWidth;
    uint outputChannels;
    uint outputHeight;

    uint outputWidth;
    uint kernelSize;
    uint stride;
    uint padding;

    uint groups;
    uint coefficientOffset;
    uint biasOffset;
    uint dispatchGroupsX;
};

RWStructuredBuffer<float> activation : register(u0);
StructuredBuffer<uint> coefficient : register(t0);

static const uint threadCount = 64u;
static const uint noBias = 0xffffffffu;

uint groupIndex(uint3 group)
{
    return group.x + group.y * dispatchGroupsX;
}

uint elementIndex(uint3 group, uint lane)
{
    return groupIndex(group) * threadCount + lane;
}

uint outputPlaneSize()
{
    return outputWidth * outputHeight;
}

bool validElement(uint index)
{
    return index < outputChannels * outputPlaneSize();
}

float multiplyAdd(float sum, uint sampleIndex, uint weightIndex)
{
    return mad(activation[sampleIndex], asfloat(coefficient[weightIndex]), sum);
}

float pointwise(float sum, uint source, uint weights, uint inputPlane, uint channels)
{
    const uint vectorEnd = channels & ~3u;
    uint channel = 0u;
    [loop]
    for (; channel < vectorEnd; channel += 4u)
    {
        sum = multiplyAdd(sum, source, weights + channel);
        sum = multiplyAdd(sum, source + inputPlane, weights + channel + 1u);
        sum = multiplyAdd(sum, source + inputPlane * 2u, weights + channel + 2u);
        sum = multiplyAdd(sum, source + inputPlane * 3u, weights + channel + 3u);
        source += inputPlane * 4u;
    }
    [loop]
    for (; channel < channels; ++channel)
    {
        sum = multiplyAdd(sum, source, weights + channel);
        source += inputPlane;
    }
    return sum;
}

float unpadded3x3(float sum, uint source, uint weights, uint inputPlane, uint channels)
{
    [loop]
    for (uint channel = 0u; channel < channels; ++channel)
    {
        [unroll]
        for (uint row = 0u; row < 3u; ++row)
        {
            const uint samples = source + row * inputWidth;
            const uint rowWeights = weights + row * 3u;
            sum = multiplyAdd(sum, samples, rowWeights);
            sum = multiplyAdd(sum, samples + 1u, rowWeights + 1u);
            sum = multiplyAdd(sum, samples + 2u, rowWeights + 2u);
        }
        source += inputPlane;
        weights += 9u;
    }
    return sum;
}

float boundedConvolution(
    float sum, uint source, uint weights, uint inputPlane, uint channels, int2 origin)
{
    const int2 beginTap = max(-origin, 0);
    const int2 endTap = min(int(kernelSize), int2(inputWidth, inputHeight) - origin);
    const uint validColumns = uint(max(endTap.x - beginTap.x, 0));
    const uint kernelArea = kernelSize * kernelSize;
    [loop]
    for (uint channel = 0u; channel < channels; ++channel)
    {
        [loop]
        for (int row = beginTap.y; row < endTap.y; ++row)
        {
            const uint sampleStart = source + uint(origin.y + row) * inputWidth + uint(origin.x + beginTap.x);
            const uint weightStart = weights + uint(row) * kernelSize + uint(beginTap.x);
            [loop]
            for (uint column = 0u; column < validColumns; ++column)
                sum = multiplyAdd(sum, sampleStart + column, weightStart + column);
        }
        source += inputPlane;
        weights += kernelArea;
    }
    return sum;
}

[numthreads(64, 1, 1)]
void Convolution(uint3 group : SV_GroupID, uint lane : SV_GroupIndex)
{
    const uint outputPlane = outputPlaneSize();
    const uint tilesPerChannel = (outputPlane + threadCount - 1u) / threadCount;
    const uint tile = groupIndex(group);
    const uint outputChannel = tile / tilesPerChannel;
    const uint spatial = (tile % tilesPerChannel) * threadCount + lane;
    if (outputChannel >= outputChannels || spatial >= outputPlane) return;

    const uint inPerGroup = inputChannels / groups;
    const uint outPerGroup = outputChannels / groups;
    const uint inputPlane = inputHeight * inputWidth;
    const uint source = input0Offset + (outputChannel / outPerGroup) * inPerGroup * inputPlane;
    const uint weights = coefficientOffset + outputChannel * inPerGroup * kernelSize * kernelSize;
    const uint2 position = uint2(spatial % outputWidth, spatial / outputWidth);
    const int2 origin = int2(position * stride) - int(padding);

    float sum = 0.0f;
    if (biasOffset != noBias) sum = asfloat(coefficient[biasOffset + outputChannel]);

    if (kernelSize == 1u)
    {
        if (all(uint2(origin) < uint2(inputWidth, inputHeight)))
        {
            const uint start = source + uint(origin.y) * inputWidth + uint(origin.x);
            sum = pointwise(sum, start, weights, inputPlane, inPerGroup);
        }
    }
    else if (kernelSize == 3u && all(origin >= 0) &&
             all(origin + 3 <= int2(inputWidth, inputHeight)))
    {
        const uint start = source + uint(origin.y) * inputWidth + uint(origin.x);
        sum = unpadded3x3(sum, start, weights, inputPlane, inPerGroup);
    }
    else
    {
        sum = boundedConvolution(sum, source, weights, inputPlane, inPerGroup, origin);
    }

    activation[outputOffset + outputChannel * outputPlane + spatial] = input1Offset != 0u ? max(0.0f, sum) : sum;
}

[numthreads(64, 1, 1)]
void Relu(uint3 group : SV_GroupID, uint lane : SV_GroupIndex)
{
    const uint index = elementIndex(group, lane);
    if (validElement(index)) activation[outputOffset + index] = max(0.0f, activation[input0Offset + index]);
}

[numthreads(64, 1, 1)]
void Add(uint3 group : SV_GroupID, uint lane : SV_GroupIndex)
{
    const uint index = elementIndex(group, lane);
    if (validElement(index))
    {
        float sum = activation[input0Offset + index] + activation[input1Offset + index];
        activation[outputOffset + index] = groups != 0u ? max(0.0f, sum) : sum;
    }
}

[numthreads(64, 1, 1)]
void Concatenate(uint3 group : SV_GroupID, uint lane : SV_GroupIndex)
{
    const uint index = elementIndex(group, lane);
    if (!validElement(index)) return;

    const uint plane = outputPlaneSize();
    const uint channel = index / plane;
    uint channelStart = 0u;
    [loop]
    for (uint input = 0u; input < inputChannels; ++input)
    {
        const uint record = coefficientOffset + input * 2u;
        const uint channelEnd = coefficient[record + 1u];
        if (channel < channelEnd)
        {
            const uint offset = coefficient[record];
            activation[outputOffset + index] = activation[offset + index - channelStart * plane];
            return;
        }
        channelStart = channelEnd;
    }
}

[numthreads(64, 1, 1)]
void NearestResize(uint3 group : SV_GroupID, uint lane : SV_GroupIndex)
{
    const uint index = elementIndex(group, lane);
    if (!validElement(index)) return;

    const uint outputPlane = outputPlaneSize();
    const uint channel = index / outputPlane;
    const uint spatial = index % outputPlane;
    const uint2 position = uint2(spatial % outputWidth, spatial / outputWidth);
    const uint2 inputExtent = uint2(inputWidth, inputHeight);
    const uint2 outputExtent = uint2(outputWidth, outputHeight);
    const uint2 sample = all(outputExtent == 2u * inputExtent)
        ? position >> 1u
        : position * inputExtent / outputExtent;
    const uint source = (channel * inputHeight + sample.y) * inputWidth + sample.x;
    activation[outputOffset + index] = activation[input0Offset + source];
}
