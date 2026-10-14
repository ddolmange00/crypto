use std::{fs::File,io::{Read,Seek,SeekFrom},time::Instant};
fn f64at(b:&[u8],i:usize)->f64{f64::from_le_bytes(b[i*8..i*8+8].try_into().unwrap())}
fn i64at(b:&[u8],i:usize)->i64{i64::from_le_bytes(b[i*8..i*8+8].try_into().unwrap())}
fn main(){
 let path=r"C:\Users\ddolm\orca\crypto\research\lab\results\btc_universe_v0.bin";let t=Instant::now();let mut f=File::open(path).unwrap();let mut hdr=[0u8;16];f.read_exact(&mut hdr).unwrap();let n=u64::from_le_bytes(hdr[8..16].try_into().unwrap()) as usize;let bytes=n*8;
 let mut data=vec![0u8;bytes*7];f.seek(SeekFrom::Start(16)).unwrap();f.read_exact(&mut data).unwrap();let load=t.elapsed();let ts=&data[0..bytes];let close=&data[5*bytes..6*bytes];
 let q=Instant::now();let mut gaps=0usize;let mut n15=0usize;let mut n1=0usize;let mut n4=0usize;let mut cand=0usize;
 for i in 1..n{let x=i64at(ts,i);if x%900==0{n15+=1}if x%3600==0{n1+=1}if x%14400==0{n4+=1}if x-i64at(ts,i-1)!=300{gaps+=1}let p=f64at(close,i-1);let c=f64at(close,i);if c>p*1.0005{cand+=1}}
 let run=q.elapsed();println!("REAL_BTC_NATIVE load_ms {:.3} scan_ms {:.3} n {} gaps {} tf {} {} {} candidates {}",load.as_secs_f64()*1000.,run.as_secs_f64()*1000.,n,gaps,n15,n1,n4,cand);
}
