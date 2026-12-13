"""Network architecture for flying41 inference."""

import torch
import torch.nn as nn
import torch.nn.functional as F


class CRBP(nn.Module):
    def __init__(s, i, o):
        super().__init__()
        s.conv = nn.Conv2d(i, o, 5, bias=False)
        s.bn = nn.BatchNorm2d(o)
        s.pool = nn.MaxPool2d(5, 1)

    def forward(s, x):
        return s.pool(s.bn(F.relu(s.conv(x))))


class FCN(nn.Module):  # architecture from the authors' inference.py
    def __init__(s):
        super().__init__()
        s.conv1, s.conv2, s.conv3, s.conv4, s.conv5 = (
            CRBP(3, 16),
            CRBP(16, 32),
            CRBP(32, 64),
            CRBP(64, 64),
            CRBP(64, 64),
        )
        s.conv6 = nn.Conv2d(64, 1, 11)
        s.dropout = nn.Dropout2d(0.2)

    def forward(s, x):
        for c in (s.conv1, s.conv2, s.conv3, s.conv4, s.conv5):
            x = s.dropout(c(x))
        return torch.sigmoid(s.conv6(x))
