<script lang="ts">
  // 데스크 셸: 승인된 시안 v8 골격을 올리고 화면 로직(desk.js)을 시작한다. 읽기 전용 — 조작은 커맨더센터 소관.
  import { onMount } from 'svelte'
  import SHELL from './lib/shell.js'
  import { startDesk } from './lib/desk.js'

  let root: HTMLDivElement
  let failed = $state('')

  onMount(() => {
    root.innerHTML = SHELL
    startDesk().catch((e: unknown) => {
      console.error('[desk] 시작 실패', e)
      failed = e instanceof Error ? e.message : String(e)
      document.getElementById('splash')?.remove()
    })
  })
</script>

<div bind:this={root}></div>
{#if failed}
  <p class="boot-fail">데스크 데이터를 읽지 못했습니다 — {failed}. 데스크 서버(:9113)·피드(crypto_desk_feed) 상태를 확인하세요.</p>
{/if}

<style>
  .boot-fail { position: fixed; left: 16px; right: 16px; bottom: 16px; padding: 12px 16px; border-radius: 8px; background: #2a1512; color: #ffb4a2; font-size: 14px; z-index: 200; }
</style>
