#!/usr/bin/env python3
"""「N 年継続するシステム」形式化スケッチのモンテカルロ検算。

モデル（LISP-CPU-CONTINUITY.md の組み立てどおり）:
  - ズレ D(t) >= 0。閾値 θ に達したら「壊れた」とする
  - 外乱：毎ステップの拡散（小さい正のバイアス＋ノイズ）と、
    たまに来る跳び（事故）
  - 修正：確率 r で検算＋修正が入り、ズレを残余 5% まで戻す。
    r が「後払いの予算率」にあたる
  - 実験1：r を掃引して寿命（初到達時間）の跳ね方を見る
  - 実験2：r を固定し、障壁 θ（前払い：マージンや証明で
    高くする側）を掃引して、寿命が θ に指数的に効くか見る

使い方: python3 continuity_mc.py
"""

import numpy as np

MU = 0.002        # 拡散のバイアス（放っておくと増える向き）
SIGMA = 0.02      # 拡散のノイズ
P_JUMP = 0.002    # 跳びの確率／ステップ
JUMP_MEAN = 0.15  # 跳びの大きさ（指数分布の平均）
RESIDUAL = 0.05   # 修正で残る割合（修正は完全でない）
HORIZON = 20000   # 打ち切り（ステップ）
WALKERS = 1500    # 同時並行の試行数


def lifetimes(r, theta, seed, mu=MU):
    """予算率 r・障壁 theta での寿命列（打ち切りは HORIZON）。"""
    rng = np.random.default_rng(seed)
    d = np.zeros(WALKERS)
    life = np.full(WALKERS, HORIZON, dtype=np.int64)
    alive = np.ones(WALKERS, dtype=bool)
    for t in range(1, HORIZON + 1):
        if not alive.any():
            break
        step = rng.normal(mu, SIGMA, WALKERS)
        d[alive] += step[alive]
        jump = rng.random(WALKERS) < P_JUMP
        d[alive & jump] += rng.exponential(JUMP_MEAN, WALKERS)[alive & jump]
        fix = rng.random(WALKERS) < r
        d[alive & fix] *= RESIDUAL
        np.maximum(d, 0.0, out=d)
        dead = alive & (d >= theta)
        life[dead] = t
        alive &= ~dead
    return life


def report(tag, r, theta, seed, mu=MU):
    life = lifetimes(r, theta, seed, mu=mu)
    survived = (life >= HORIZON).mean() * 100
    med = int(np.median(life))
    print(f"{tag:22s} r={r:<7g} θ={theta:<4g} "
          f"寿命中央値={med:>6d}  生存率@地平={survived:5.1f}%")
    return med, survived


def main():
    print(f"walkers={WALKERS} horizon={HORIZON} "
          f"拡散 μ={MU} σ={SIGMA} 跳び p={P_JUMP} 平均={JUMP_MEAN}")
    print("--- 実験1：後払い予算率 r の掃引（θ=1.0） ---")
    for i, r in enumerate([0.0, 0.0005, 0.001, 0.002, 0.0035,
                           0.005, 0.0075, 0.01, 0.02, 0.03, 0.05, 0.08]):
        report("exp1", r, 1.0, seed=1000 + i)
    print("--- 実験2：障壁 θ の掃引（r=0.002、拡散にバイアスあり） ---")
    for i, th in enumerate([0.6, 0.8, 1.0, 1.3, 1.6]):
        report("exp2", 0.002, th, seed=2000 + i)
    print("--- 実験3：障壁 θ の掃引（r=0.002、バイアスなし＝ノイズ支配） ---")
    for i, th in enumerate([0.6, 0.8, 1.0, 1.3, 1.6]):
        report("exp3", 0.002, th, seed=3000 + i, mu=0.0)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
