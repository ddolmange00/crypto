"""Synthetic contracts, read-only fixture DBs, chronology and end-to-end wiring."""
import hashlib
import json
import math
import sqlite3
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from ..models import Bar, Event, Fact
from ..catalog import REGISTRY, Policy
from ..management import Campaign
from ..test_contracts import scenario, candle, event
from .activation import Activation, Armed
from .data_reader import Selection, read_selection, connect_readonly, normalize, COLUMNS
from .execution import ScopedSimulator
from .management_feed import ManagementFeed
from .pipeline import Pipeline, run_streams
from .relative_strength import RelativeStrength, RSConfig
from .timeframes import FrameBook, FrameConfig, FrameState, Pivot


def bar(i=0, o=100, h=101, l=99, c=100, symbol='BTCUSDT'):
    return Bar(symbol,i*300,(i+1)*300,(i+1)*300,o,h,l,c,1.,'BINANCE_SPOT|fixture')


def db_row(i=0, **kwargs):
